from __future__ import annotations
from repairs.sms_templates import sms_event_is_enabled_for_recipient


from decimal import Decimal, InvalidOperation
from datetime import timedelta

from django.contrib import messages
from django.conf import settings
from django.core.exceptions import SuspiciousOperation
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from customers.models import Customer
from repairs.models import RepairNotification, SmsProviderSetting
from repairs.sms_service import send_sms
from repairs.sms_templates import render_configured_sms
from saas.models import Organization, PaymentCallbackRoute, PersonalPaymentLink
from saas.services import active_module_codes_for, public_schema_context, tenant_schema_context

from .gateways import GatewayError, start_payment, verify_payment, zarinpal_interstitial_url
from .accounting import invoice_outstanding_amount, synchronize_invoice_credit_balance
from .models import (
    AccountParty,
    FinancialTransaction,
    Invoice,
    PaymentGatewaySetting,
    PersonalPaymentTransaction,
)

PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _absolute_payment_callback_url(request, callback_path: str) -> str:
    """Build callbacks on the dedicated payment host when it is configured."""
    public_base = (
        getattr(settings, "PAYMENT_PUBLIC_SITE_URL", "")
        or getattr(settings, "PUBLIC_SITE_URL", "")
        or ""
    ).strip().rstrip("/")
    if public_base:
        return f"{public_base}/{callback_path.lstrip('/')}"
    return request.build_absolute_uri(callback_path)


def _digits(value):
    return "".join(ch for ch in str(value or "").translate(PERSIAN_DIGITS) if ch.isdigit())


def _phone(value):
    raw = _digits(value)
    if raw.startswith("98") and len(raw) == 12:
        raw = "0" + raw[2:]
    if len(raw) == 10 and raw.startswith("9"):
        raw = "0" + raw
    return raw if len(raw) == 11 and raw.startswith("09") else ""


def _money(value):
    raw = str(value or "").translate(PERSIAN_DIGITS).replace(",", "").replace("٬", "").strip()
    try:
        return Decimal(raw or "0").quantize(Decimal("1"))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _invoice_due(invoice):
    return invoice_outstanding_amount(invoice)


def _customer_debt(customer):
    total = Decimal("0")
    for invoice in Invoice.objects.filter(repair__device__customer=customer, is_paid=False).only(
        "total_cost", "discount_amount", "deposit_amount", "paid_amount", "credit_amount"
    ):
        total += _invoice_due(invoice)
    return total


def _resolve_link(public_id):
    with public_schema_context():
        link = (
            PersonalPaymentLink.objects.select_related("organization")
            .filter(public_id=public_id, is_active=True)
            .first()
        )
        if not link or not link.organization or not link.organization.panel_enabled:
            raise Http404("لینک پرداخت فعال نیست.")
        module_codes = active_module_codes_for(link.organization)
        if not ({"accounting", "online-payment"} & set(module_codes)):
            raise Http404("ماژول مالی این پنل فعال نیست.")
        organization = link.organization
        snapshot = {
            "public_id": link.public_id,
            "title": link.title,
            "gateway_code": link.gateway_code,
            "minimum": Decimal(link.minimum_amount_toman or 0),
            "maximum": Decimal(link.maximum_amount_toman or 0),
        }
    return organization, snapshot


def _callback_payload(request):
    payload = {}
    for source in (request.GET, request.POST):
        if len(source) > 50:
            raise SuspiciousOperation("Payment callback contains too many fields")
        for key in source.keys():
            values = [str(value)[:1000] for value in source.getlist(key)[:10]]
            payload[str(key)[:100]] = values if len(values) > 1 else (values[0] if values else "")
    return payload


def _resume_payment(request, payment):
    setting = payment.gateway_setting
    if setting.gateway in {"sep", "sadad"}:
        return render(request, "billing/payment_redirect.html", {"payment": payment, "form_action": setting.payment_url, "form_fields": {"Token": payment.token}})
    if setting.gateway == "mellat":
        return render(request, "billing/payment_redirect.html", {"payment": payment, "form_action": setting.payment_url, "form_fields": {"RefId": payment.token}})
    if setting.gateway == "zarinpal":
        return redirect(zarinpal_interstitial_url(payment.token, sandbox=bool(setting.sandbox)))
    if setting.gateway == "zibal":
        return redirect(f"{setting.payment_url.rstrip('/')}/{payment.token}")
    raise GatewayError("ادامه تراکنش قبلی ممکن نیست.")


@never_cache
@require_http_methods(["GET", "POST"])
def personal_payment_page(request, public_id):
    organization, link = _resolve_link(public_id)
    with tenant_schema_context(organization.schema_name):
        gateway = PaymentGatewaySetting.all_objects.filter(
            organization=organization,
            gateway=link["gateway_code"],
            is_active=True,
        ).first()
        if not gateway or not gateway.is_configured:
            return render(request, "billing/personal_payment_page.html", {"organization": organization, "link": link, "gateway_ready": False})

        context = {"organization": organization, "link": link, "gateway_ready": True}
        if request.method == "GET":
            return render(request, "billing/personal_payment_page.html", context)

        phone = _phone(request.POST.get("phone"))
        amount = _money(request.POST.get("amount"))
        if not phone:
            messages.error(request, "شماره موبایل معتبر وارد کنید.")
            return render(request, "billing/personal_payment_page.html", context | {"entered_phone": request.POST.get("phone", ""), "entered_amount": request.POST.get("amount", "")})
        customer = Customer.objects.filter(phone=phone).order_by("id").first()
        if not customer:
            messages.error(request, "اطلاعات واردشده با حساب بدهکار فعال تطبیق ندارد.")
            return render(request, "billing/personal_payment_page.html", context | {"entered_phone": phone, "entered_amount": request.POST.get("amount", "")})
        debt = _customer_debt(customer)
        if debt <= 0:
            messages.info(request, "اطلاعات واردشده با حساب بدهکار فعال تطبیق ندارد.")
            return render(request, "billing/personal_payment_page.html", context | {"entered_phone": phone})
        if amount <= 0:
            amount = debt
        if (amount < link["minimum"] and amount != debt) or amount > link["maximum"]:
            messages.error(request, "مبلغ خارج از محدوده مجاز این لینک است؛ تسویه کامل مانده‌های کمتر از حداقل مجاز است.")
            return render(request, "billing/personal_payment_page.html", context | {"entered_phone": phone, "entered_amount": amount})
        if amount > debt:
            messages.error(request, "مبلغ واردشده برای این حساب قابل پرداخت نیست.")
            return render(request, "billing/personal_payment_page.html", context | {"entered_phone": phone, "entered_amount": amount})

        party = (
            AccountParty.objects.filter(phone=phone, kind="customer").order_by("ledger_only", "id").first()
            or AccountParty.objects.filter(phone=phone, kind="colleague").order_by("ledger_only", "id").first()
        )
        if party is None:
            party = AccountParty.objects.create(phone=phone, kind="customer", name=customer.name)
        if customer.name and party.name != customer.name:
            party.name = customer.name
            party.save(update_fields=["name"])

        stale_before = timezone.now() - timedelta(minutes=20)
        try:
            with transaction.atomic():
                PersonalPaymentTransaction.objects.filter(
                    party=party, status__in=["created", "pending"], token="", created_at__lt=stale_before
                ).update(status="expired", failure_message="مهلت شروع پرداخت پایان یافت.")
                pending = PersonalPaymentTransaction.objects.select_for_update().filter(
                    party=party,
                    link_public_id=link["public_id"],
                    status__in=["created", "pending"],
                ).order_by("-created_at").first()
                if pending:
                    if Decimal(pending.amount_toman or 0) == amount and pending.token:
                        return _resume_payment(request, pending)
                    messages.info(request, "یک پرداخت باز برای این حساب وجود دارد؛ برای جلوگیری از پرداخت هم‌زمان، ابتدا همان تراکنش را تکمیل کنید یا پس از انقضا دوباره تلاش کنید.")
                    return render(request, "billing/personal_payment_page.html", context | {"entered_phone": phone, "entered_amount": amount})
                payment = PersonalPaymentTransaction.objects.create(
                    link_public_id=link["public_id"],
                    party=party,
                    customer_name=customer.name,
                    customer_phone=phone,
                    gateway_setting=gateway,
                    gateway_code=gateway.gateway,
                    amount_toman=amount,
                    debt_before_toman=debt,
                    organization=organization,
                    status="pending",
                )
        except IntegrityError:
            pending = PersonalPaymentTransaction.objects.filter(
                party=party,
                link_public_id=link["public_id"],
                status__in=["created", "pending"],
            ).order_by("-created_at").first()
            if pending and Decimal(pending.amount_toman or 0) == amount and pending.token:
                return _resume_payment(request, pending)
            messages.info(request, "یک درخواست پرداخت هم‌زمان برای این مبلغ ثبت شده است؛ از ایجاد پرداخت تکراری جلوگیری شد.")
            return render(request, "billing/personal_payment_page.html", context | {"entered_phone": phone, "entered_amount": amount})

        with public_schema_context():
            PaymentCallbackRoute.objects.update_or_create(
                transaction_public_id=payment.public_id,
                defaults={"organization": organization},
            )
        callback_path = reverse("payments:personal_callback", kwargs={"transaction_id": payment.public_id})
        callback_url = _absolute_payment_callback_url(request, callback_path)
        if not callback_url.startswith("https://") and not gateway.sandbox:
            payment.status = "failed"
            payment.failure_message = "درگاه واقعی به callback امن HTTPS نیاز دارد."
            payment.save(update_fields=["status", "failure_message", "updated_at"])
            messages.error(request, payment.failure_message)
            return render(request, "billing/personal_payment_page.html", context)
        try:
            result = start_payment(gateway, payment, callback_url, phone)
        except GatewayError as exc:
            payment.failure_message = (exc.message or "شروع پرداخت قطعی نشد.")[:500]
            payment.response_payload = exc.raw if isinstance(exc.raw, dict) else {"raw": str(exc.raw or "")[:1000]}
            payment.save(update_fields=["failure_message", "response_payload", "updated_at"])
            messages.error(request, "شروع پرداخت قطعی نشد. برای جلوگیری از برداشت تکراری چند دقیقه بعد وضعیت را دوباره بررسی کنید.")
            return render(request, "billing/personal_payment_page.html", context)

        payment.status = "pending"
        payment.token = result.token[:300]
        payment.authority = result.token[:180] if gateway.gateway == "zarinpal" else ""
        payment.request_payload = result.safe_request
        payment.response_payload = result.raw
        payment.save(update_fields=["status", "token", "authority", "request_payload", "response_payload", "updated_at"])
        if result.form_action:
            return render(request, "billing/payment_redirect.html", {"payment": payment, "form_action": result.form_action, "form_fields": result.form_fields})
        return redirect(result.redirect_url)


def _allocate_payment(locked):
    customer = Customer.objects.filter(phone=locked.customer_phone).order_by("id").first()
    if not customer:
        raise GatewayError("پرونده مشتری برای تسویه پیدا نشد.")
    invoices = list(
        Invoice.objects.select_for_update()
        .filter(repair__device__customer=customer, is_paid=False)
        .select_related("repair")
        .order_by("repair__created_at", "id")
    )
    debt_before = sum((_invoice_due(invoice) for invoice in invoices), Decimal("0"))
    remaining_payment = Decimal(locked.amount_toman or 0)
    allocated = Decimal("0")
    allocations = []
    for invoice in invoices:
        due = _invoice_due(invoice)
        if due <= 0:
            invoice.credit_amount = Decimal("0")
            invoice.is_paid = True
            invoice.paid_at = invoice.paid_at or timezone.now()
            invoice.save(update_fields=["credit_amount", "is_paid", "paid_at"])
            continue
        portion = min(remaining_payment, due)
        if portion <= 0:
            break
        invoice.paid_amount = Decimal(invoice.paid_amount or 0) + portion
        remaining_payment -= portion
        allocated += portion
        allocations.append((invoice, portion))
        due_after = synchronize_invoice_credit_balance(invoice)
        invoice.is_paid = due_after <= 0
        invoice.paid_at = (invoice.paid_at or timezone.now()) if invoice.is_paid else None
        invoice.save(update_fields=["paid_amount", "credit_amount", "is_paid", "paid_at"])
    debt_after = sum((_invoice_due(invoice) for invoice in invoices), Decimal("0"))
    for invoice, portion in allocations:
        FinancialTransaction.objects.create(
            organization=locked.organization,
            kind="receipt",
            amount=portion,
            method="gateway",
            party=locked.party,
            invoice=invoice,
            description=(
                f"پرداخت لینک شخصی برای قبض {invoice.repair.code} "
                f"| مرجع {locked.reference_id or locked.order_id}"
            ),
            document_date=timezone.localdate().isoformat(),
        )
    if remaining_payment > 0:
        FinancialTransaction.objects.create(
            organization=locked.organization,
            kind="receipt",
            amount=remaining_payment,
            method="gateway",
            party=locked.party,
            invoice=None,
            description=f"بستانکاری ناشی از اضافه‌پرداخت لینک شخصی | مرجع {locked.reference_id or locked.order_id}",
            document_date=timezone.localdate().isoformat(),
        )
    return debt_before, debt_after, allocated, (allocations[0][0] if allocations else None)


def _send_payment_notification(payment_id):
    now = timezone.now()
    claim_timeout = now - timedelta(minutes=5)
    with transaction.atomic():
        payment = (
            PersonalPaymentTransaction.objects.select_for_update()
            .select_related("party")
            .filter(pk=payment_id)
            .first()
        )
        if not payment or payment.notification_sent_at or payment.status != "paid":
            return
        if payment.notification_claimed_at and payment.notification_claimed_at >= claim_timeout:
            return
        payment.notification_claimed_at = now
        payment.save(update_fields=["notification_claimed_at", "updated_at"])

    status_text = "حساب شما تسویه شد." if payment.debt_after_toman <= 0 else "پرداخت از بدهی شما کسر شد."
    context = {
        "customer_name": (payment.customer_name or "مشتری").split()[-1],
        "payment_amount": f"{int(payment.amount_toman):,}",
        "amount_due": f"{int(payment.debt_after_toman):,}",
        "tracking_code": payment.reference_id or payment.order_id,
        "account_status": status_text,
    }
    rendered = render_configured_sms(
        "personal_payment_success",
        context,
        fallback_body=(
            "%customer_name% عزیز؛ پرداخت %payment_amount% تومان با رهگیری %tracking_code% ثبت شد. "
            "%account_status% مانده جدید: %amount_due% تومان."
        ),
    )
    organization = payment.organization
    if not sms_event_is_enabled_for_recipient(
        organization, "personal_payment_success", phone=payment.customer_phone,
    ):
        # This is a completed notification decision, not a provider delivery.
        # The explicit error code preserves that distinction for reconciliation.
        with transaction.atomic():
            locked = PersonalPaymentTransaction.objects.select_for_update().get(pk=payment_id)
            locked.notification_error = "SMS_SKIPPED_BY_TENANT_OR_CUSTOMER_PREFERENCE"
            locked.notification_sent_at = timezone.now()
            locked.notification_claimed_at = None
            locked.save(update_fields=["notification_error", "notification_sent_at", "notification_claimed_at", "updated_at"])
        return
    try:
        result = send_sms(
            SmsProviderSetting.current(),
            payment.customer_phone,
            rendered.body,
            pattern_code=rendered.pattern_code,
            pattern_params=rendered.pattern_params,
        )
    except Exception as exc:
        with transaction.atomic():
            locked = PersonalPaymentTransaction.objects.select_for_update().get(pk=payment_id)
            locked.notification_error = f"خطای غیرمنتظره ارسال پیامک: {exc}"[:500]
            locked.notification_claimed_at = None
            locked.save(update_fields=["notification_error", "notification_claimed_at", "updated_at"])
        return

    with transaction.atomic():
        locked = PersonalPaymentTransaction.objects.select_for_update().get(pk=payment_id)
        locked.notification_message_id = result.message_id or ""
        locked.notification_error = "" if result.success else (result.error or "ارسال پیامک ناموفق بود")[:500]
        locked.notification_sent_at = timezone.now() if result.success else None
        locked.notification_claimed_at = None
        locked.save(update_fields=[
            "notification_message_id",
            "notification_error",
            "notification_sent_at",
            "notification_claimed_at",
            "updated_at",
        ])


@never_cache
@sensitive_post_parameters()
@csrf_exempt
@require_http_methods(["GET", "POST"])
def personal_payment_callback(request, transaction_id):
    with public_schema_context():
        route = PaymentCallbackRoute.objects.select_related("organization").filter(transaction_public_id=transaction_id).first()
    if not route or not route.organization:
        raise Http404("تراکنش پرداخت پیدا نشد.")
    organization = route.organization
    with tenant_schema_context(organization.schema_name):
        payment = PersonalPaymentTransaction.objects.select_related("gateway_setting", "party").filter(public_id=transaction_id).first()
        if not payment:
            raise Http404("تراکنش پرداخت پیدا نشد.")
        if payment.status == "paid":
            _send_payment_notification(payment.pk)
            return render(request, "billing/personal_payment_result.html", {"payment": payment, "success": True, "organization": organization, "replayed": True})
        payload = _callback_payload(request)
        payment.callback_payload = payload
        payment.save(update_fields=["callback_payload", "updated_at"])
        try:
            verified = verify_payment(payment.gateway_setting, payment, payload)
        except GatewayError as exc:
            with transaction.atomic():
                locked = PersonalPaymentTransaction.objects.select_for_update().get(pk=payment.pk)
                if locked.status != "paid":
                    locked.failure_message = (exc.message or "نتیجه تراکنش هنوز قطعی نیست.")[:500]
                    locked.response_payload = exc.raw if isinstance(exc.raw, dict) else {"raw": str(exc.raw or "")[:1000]}
                    locked.save(update_fields=["failure_message", "response_payload", "updated_at"])
            payment.refresh_from_db()
            return render(request, "billing/personal_payment_result.html", {"payment": payment, "success": False, "organization": organization})
        if not verified.success:
            with transaction.atomic():
                locked = PersonalPaymentTransaction.objects.select_for_update().get(pk=payment.pk)
                if locked.status != "paid":
                    locked.status = "failed"
                    locked.failure_message = (verified.message or "تراکنش توسط درگاه تأیید نشد.")[:500]
                    locked.response_payload = verified.raw or {}
                    locked.verified_at = timezone.now()
                    locked.save(update_fields=["status", "failure_message", "response_payload", "verified_at", "updated_at"])
            payment.refresh_from_db()
            return render(request, "billing/personal_payment_result.html", {"payment": payment, "success": False, "organization": organization})
        try:
            with transaction.atomic():
                locked = PersonalPaymentTransaction.objects.select_for_update().select_related("gateway_setting", "party").get(pk=payment.pk)
                if locked.status != "paid":
                    locked.reference_id = str(verified.reference_id or locked.reference_id or locked.order_id)[:180]
                    locked.sale_reference_id = str(verified.sale_reference_id or locked.sale_reference_id)[:180]
                    locked.card_pan = str(verified.card_pan or locked.card_pan)[:80]
                    locked.response_payload = verified.raw or {}
                    debt_before, debt_after, allocated, _invoice = _allocate_payment(locked)
                    locked.debt_before_toman = debt_before
                    locked.debt_after_toman = debt_after
                    locked.allocated_amount_toman = allocated
                    locked.status = "paid"
                    locked.failure_message = ""
                    locked.verified_at = timezone.now()
                    locked.paid_at = timezone.now()
                    locked.save(update_fields=[
                        "reference_id", "sale_reference_id", "card_pan", "response_payload",
                        "debt_before_toman", "debt_after_toman", "allocated_amount_toman",
                        "status", "failure_message", "verified_at", "paid_at", "updated_at",
                    ])
        except GatewayError as exc:
            with transaction.atomic():
                locked = PersonalPaymentTransaction.objects.select_for_update().get(pk=payment.pk)
                if locked.status != "paid":
                    locked.reference_id = str(verified.reference_id or locked.reference_id)[:180]
                    locked.sale_reference_id = str(verified.sale_reference_id or locked.sale_reference_id)[:180]
                    locked.card_pan = str(verified.card_pan or locked.card_pan)[:80]
                    locked.response_payload = verified.raw or {}
                    locked.verified_at = timezone.now()
                    locked.failure_message = (exc.message or "پرداخت تأیید شد اما تخصیص بدهی نیازمند بررسی است.")[:500]
                    locked.save(update_fields=[
                        "reference_id", "sale_reference_id", "card_pan", "response_payload",
                        "verified_at", "failure_message", "updated_at",
                    ])
            payment.refresh_from_db()
            return render(request, "billing/personal_payment_result.html", {"payment": payment, "success": False, "organization": organization})
        _send_payment_notification(payment.pk)
        payment.refresh_from_db()
        return render(request, "billing/personal_payment_result.html", {"payment": payment, "success": True, "organization": organization})
