from __future__ import annotations

from datetime import timedelta
import re
from decimal import Decimal

from django.contrib import messages
from django.conf import settings
from django.core import signing
from django.core.exceptions import SuspiciousOperation
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from repairs.models import CustomerRepairRequest, Repair, RepairNotification, WorkshopProfile
from saas.models import CourierDeliveryMission, Organization, PaymentCallbackRoute
from saas.context import reset_current_organization_id, set_current_organization_id
from saas.services import public_schema_context

from .accounting import invoice_outstanding_amount, synchronize_invoice_credit_balance
from .gateways import GatewayError, start_payment, verify_payment, zarinpal_interstitial_url
from .models import AccountParty, FinancialTransaction, Invoice, PaymentGatewaySetting, PaymentTransaction


def _safe_money(value):
    try:
        return Decimal(str(value or 0))
    except Exception:
        return Decimal("0")


def _invoice_payable(invoice):
    return invoice_outstanding_amount(invoice)


def _callback_payload(request):
    payload = {}
    for source in (request.GET, request.POST):
        if len(source) > 50:
            raise SuspiciousOperation("Payment callback contains too many fields")
        for key in source.keys():
            safe_key = str(key)[:100]
            values = [str(value)[:1000] for value in source.getlist(key)[:10]]
            payload[safe_key] = values if len(values) > 1 else (values[0] if values else "")
    return payload


def _render_callback(request, payment, *, success, replayed=False):
    return render(
        request,
        "billing/payment_callback.html",
        {"payment": payment, "success": success, "replayed": replayed},
    )


def _customer_portal_url(repair):
    return reverse("repairs:customer_review", kwargs={"code": repair.code})


def _document_date():
    try:
        import jdatetime

        return jdatetime.datetime.fromgregorian(datetime=timezone.localtime(timezone.now())).strftime("%Y/%m/%d")
    except Exception:
        return timezone.localdate().isoformat()


def _account_party_for_repair(repair, organization_id):
    customer = repair.device.customer
    party = AccountParty.all_objects.filter(
        organization_id=organization_id, phone=customer.phone, kind="customer"
    ).first()
    if party:
        if customer.name and party.name != customer.name:
            party.name = customer.name
            party.save(update_fields=["name"])
        return party
    return AccountParty.all_objects.create(
        organization_id=organization_id, name=customer.name, phone=customer.phone, kind="customer"
    )


def _notify_once(repair, kind, message, link=""):
    if RepairNotification.objects.filter(repair=repair, kind=kind, message=message).exists():
        return
    RepairNotification.objects.create(
        repair=repair,
        kind=kind,
        channel="internal",
        recipient="پنل",
        message=message,
        link=link,
        delivery_status="manual_done",
        is_sent=True,
        sent_at=timezone.now(),
    )


def _publish_courier_mission_if_ready(repair, invoice, customer_request, reference):
    """Publish one cross-tenant courier mission after the workshop is fully paid."""
    if not customer_request or not customer_request.courier_requested:
        return None
    if repair.status != "done" or repair.repair_result != "success" or not invoice:
        return None
    if _invoice_payable(invoice) > 0:
        return None
    if customer_request.pickup_fee_required and customer_request.pickup_fee_payment_status != "paid":
        return None
    if not customer_request.courier_terms_accepted_at:
        return None
    customer = repair.device.customer
    customer_courier_fee = _safe_money(customer_request.pickup_fee_amount)
    courier_fee = customer_courier_fee
    if customer_request.pickup_fee_policy == "workshop_free":
        workshop = WorkshopProfile.all_objects.filter(organization_id=repair.organization_id).order_by("id").first()
        courier_fee = _safe_money(getattr(workshop, "courier_fee", 0))
    repair_amount = _safe_money(invoice.total_cost)
    organization_id = repair.organization_id
    if not organization_id:
        return None
    with public_schema_context():
        mission, created = CourierDeliveryMission.objects.get_or_create(
            workshop_id=organization_id,
            repair_id=repair.id,
            defaults={
                "repair_code": str(repair.code),
                "status": "available",
                "payment_status": "paid",
            },
        )
        mission.repair_code = str(repair.code)
        mission.customer_name = customer.name or ""
        mission.customer_phone = customer.phone or ""
        mission.destination_province = getattr(customer, "province", "") or ""
        mission.destination_city = getattr(customer, "city", "") or ""
        mission.destination_address = customer_request.pickup_address or customer_request.pickup_address_map or getattr(customer, "address", "") or ""
        mission.destination_latitude = customer_request.pickup_lat
        mission.destination_longitude = customer_request.pickup_lng
        mission.repair_amount_toman = repair_amount
        mission.courier_fee_toman = courier_fee
        mission.total_paid_toman = repair_amount + customer_courier_fee
        mission.payment_status = "paid"
        mission.payment_reference = str(reference or "")[:180]
        mission.terms_accepted_at = customer_request.courier_terms_accepted_at
        mission.paid_at = mission.paid_at or timezone.now()
        if created or mission.status in {"payment_pending", "cancelled"}:
            mission.status = "available"
            mission.assigned_courier = None
            mission.accepted_at = None
            mission.picked_up_at = None
            mission.delivered_at = None
        mission.metadata = {
            **(mission.metadata or {}),
            "pickup_date": customer_request.pickup_date,
            "pickup_time": customer_request.pickup_time,
            "pickup_eta_minutes": customer_request.pickup_eta_minutes,
            "source": "repair_customer_portal",
            "courier_fee_payer": "workshop" if customer_request.pickup_fee_policy == "workshop_free" else "customer",
        }
        mission.save()
    _notify_once(
        repair,
        "courier_requested",
        f"پرداخت تعمیر و پیک قبض {repair.code} قطعی شد و مأموریت برای پیک‌های فعال منتشر شد. مبلغ کل: {int(repair_amount + courier_fee):,} تومان | مرجع: {reference}",
        reverse("repairs:detail", kwargs={"repair_id": repair.id}),
    )
    return mission


def _finalize_success(payment, verified):
    """Finalize exactly once. Caller must pass a locked PaymentTransaction."""
    if payment.status == "paid":
        return

    repair = payment.repair
    invoice = payment.invoice
    customer_request = payment.customer_request
    organization_id = payment.organization_id
    if not organization_id:
        raise GatewayError("سازمان تراکنش پرداخت مشخص نیست؛ تخصیص مالی متوقف شد.")
    if repair.organization_id != organization_id:
        raise GatewayError("تراکنش پرداخت با فضای کاری قبض هم‌خوان نیست.")
    if invoice and invoice.organization_id != organization_id:
        raise GatewayError("فاکتور پرداخت با فضای کاری تراکنش هم‌خوان نیست.")
    if customer_request and customer_request.organization_id != organization_id:
        raise GatewayError("درخواست مشتری با فضای کاری تراکنش هم‌خوان نیست.")
    amount = _safe_money(payment.amount_toman)
    gateway_label = payment.gateway_setting.get_gateway_display()
    reference = verified.reference_id or verified.sale_reference_id or payment.order_id
    party = _account_party_for_repair(repair, organization_id)

    if payment.purpose in {"invoice", "invoice_and_pickup"}:
        if not invoice:
            raise GatewayError("فاکتور مرتبط با تراکنش پیدا نشد.")
        pickup_component = Decimal("0")
        if payment.purpose == "invoice_and_pickup":
            if not customer_request or not customer_request.courier_requested:
                raise GatewayError("درخواست پیک مرتبط با پرداخت ترکیبی پیدا نشد.")
            pickup_component = min(_safe_money(customer_request.pickup_fee_amount), amount)
        invoice_component = max(amount - pickup_component, Decimal("0"))
        current_due = _invoice_payable(invoice)
        applied_amount = min(invoice_component, current_due) if current_due > 0 else Decimal("0")
        overpayment = max(invoice_component - applied_amount, Decimal("0"))
        if applied_amount > 0:
            invoice.paid_amount = _safe_money(invoice.paid_amount) + applied_amount
        remaining = synchronize_invoice_credit_balance(invoice)
        invoice.is_paid = remaining == 0
        invoice.paid_at = timezone.now() if invoice.is_paid else None
        invoice.save(update_fields=["paid_amount", "credit_amount", "is_paid", "paid_at"])

        if applied_amount > 0:
            FinancialTransaction.objects.create(
                organization_id=organization_id,
                kind="receipt",
                amount=applied_amount,
                method="gateway",
                party=party,
                invoice=invoice,
                description=f"پرداخت آنلاین قبض {repair.code} از {gateway_label} | مرجع {reference}",
                document_date=_document_date(),
            )
        if overpayment > 0:
            FinancialTransaction.objects.create(
                organization_id=organization_id,
                kind="receipt",
                amount=overpayment,
                method="gateway",
                party=party,
                invoice=None,
                description=(
                    f"بستانکاری مشتری بابت مازاد پرداخت قبض {repair.code} "
                    f"از {gateway_label} | مرجع {reference}"
                ),
                document_date=_document_date(),
            )
        if customer_request:
            customer_request.payment_method = "gateway"
            update_fields = ["payment_method", "updated_at"]
            if payment.purpose == "invoice_and_pickup":
                customer_request.pickup_fee_payment_status = "paid"
                customer_request.pickup_fee_paid_at = timezone.now()
                customer_request.pickup_fee_tracking_code = str(reference)[:80]
                customer_request.pickup_fee_note = f"پرداخت ترکیبی از {gateway_label}"
                update_fields.extend([
                    "pickup_fee_payment_status", "pickup_fee_paid_at",
                    "pickup_fee_tracking_code", "pickup_fee_note",
                ])
                if pickup_component > 0:
                    FinancialTransaction.objects.create(
                        organization_id=organization_id,
                        kind="receipt",
                        amount=pickup_component,
                        method="gateway",
                        party=party,
                        invoice=None,
                        description=f"کرایه پیک در پرداخت ترکیبی قبض {repair.code} از {gateway_label} | مرجع {reference}",
                        document_date=_document_date(),
                    )
            customer_request.save(update_fields=update_fields)
        _publish_courier_mission_if_ready(repair, invoice, customer_request, reference)
        _notify_once(
            repair,
            "customer_paid",
            f"پرداخت آنلاین قبض {repair.code} از {gateway_label} انجام شد. مبلغ: {int(amount):,} تومان"
            f"{' شامل کرایه پیک' if payment.purpose == 'invoice_and_pickup' else ''} | مرجع: {reference}",
            _customer_portal_url(repair),
        )

    elif payment.purpose == "pickup_fee":
        if not customer_request:
            raise GatewayError("درخواست پیک مرتبط با تراکنش پیدا نشد.")
        if customer_request.pickup_fee_payment_status != "paid":
            FinancialTransaction.objects.create(
                organization_id=organization_id,
                kind="receipt",
                amount=amount,
                method="gateway",
                party=party,
                invoice=None,
                description=f"پرداخت کرایه پیک قبض {repair.code} از {gateway_label} | مرجع {reference}",
                document_date=_document_date(),
            )
            customer_request.pickup_fee_payment_status = "paid"
            customer_request.pickup_fee_paid_at = timezone.now()
            customer_request.pickup_fee_tracking_code = str(reference)[:80]
            customer_request.pickup_fee_note = f"پرداخت از {gateway_label}"
            customer_request.save(
                update_fields=[
                    "pickup_fee_payment_status",
                    "pickup_fee_paid_at",
                    "pickup_fee_tracking_code",
                    "pickup_fee_note",
                    "updated_at",
                ]
            )
            _publish_courier_mission_if_ready(repair, invoice, customer_request, reference)
            _notify_once(
                repair,
                "pickup_fee_paid",
                f"کرایه پیک قبض {repair.code} از {gateway_label} پرداخت شد. مبلغ: {int(amount):,} تومان | مرجع: {reference}",
                _customer_portal_url(repair),
            )
    else:
        raise GatewayError("نوع پرداخت پشتیبانی نمی‌شود.")

    payment.status = "paid"
    payment.reference_id = str(verified.reference_id or payment.reference_id)[:180]
    payment.sale_reference_id = str(verified.sale_reference_id or payment.sale_reference_id)[:180]
    payment.card_pan = str(verified.card_pan or payment.card_pan)[:80]
    payment.response_payload = verified.raw or {}
    payment.failure_message = ""
    payment.verified_at = timezone.now()
    payment.paid_at = timezone.now()
    payment.save(
        update_fields=[
            "status",
            "reference_id",
            "sale_reference_id",
            "card_pan",
            "response_payload",
            "failure_message",
            "verified_at",
            "paid_at",
            "updated_at",
        ]
    )


def _resume_pending_payment(request, payment):
    setting = payment.gateway_setting
    if setting.gateway in {"sep", "sadad"}:
        return render(
            request,
            "billing/payment_redirect.html",
            {"payment": payment, "form_action": setting.payment_url, "form_fields": {"Token": payment.token}},
        )
    if setting.gateway == "mellat":
        return render(
            request,
            "billing/payment_redirect.html",
            {"payment": payment, "form_action": setting.payment_url, "form_fields": {"RefId": payment.token}},
        )
    if setting.gateway == "zarinpal":
        return redirect(zarinpal_interstitial_url(payment.token, sandbox=bool(setting.sandbox)))
    if setting.gateway == "zibal":
        return redirect(f"{setting.payment_url.rstrip('/')}/{payment.token}")
    messages.error(request, "امکان ادامه این تراکنش وجود ندارد؛ چند دقیقه بعد دوباره تلاش کنید.")
    return redirect(_customer_portal_url(payment.repair))


def _payment_route_from_request(request, repair_code):
    token = (request.POST.get("tenant_token") or "").strip()
    if token:
        try:
            payload = signing.loads(
                token,
                salt="iranfixit-public-payment-route-v1",
                max_age=60 * 30,
            )
        except signing.BadSignature:
            return None, "نشانی امن پرداخت منقضی یا نامعتبر است. صفحه پیگیری را دوباره باز کنید."
        if str(payload.get("repair_code") or "") != str(repair_code):
            return None, "کد قبض با نشانی امن پرداخت مطابقت ندارد."
        organization_id = payload.get("organization_id")
        schema_name = str(payload.get("schema_name") or "").strip()
        repair_id = payload.get("repair_id")
        if not organization_id or not schema_name or not repair_id:
            return None, "اطلاعات مسیر پرداخت ناقص است."
        if getattr(settings, "ENABLE_DJANGO_TENANTS", False):
            from django_tenants.utils import schema_context
            with schema_context("public"):
                organization = Organization.objects.filter(
                    pk=organization_id,
                    status__in=["trial", "active", "suspended"],
                ).first()
                schema_allowed = Organization.objects.filter(schema_name=schema_name).exists()
            if not organization or not schema_allowed:
                return None, "تعمیرگاه مرتبط با پرداخت در دسترس نیست."
        else:
            organization = Organization.objects.filter(pk=organization_id).first()
        return {
            "organization": organization,
            "schema_name": schema_name,
            "repair_id": int(repair_id),
        }, ""

    # Fail closed: a receipt code alone is not authorization to start a
    # payment. The verified details page always renders a short-lived signed
    # tenant route token, so old pages only need a refresh.
    return None, "نشانی امن پرداخت موجود نیست یا منقضی شده است. پس از تأیید شماره موبایل، صفحه جزئیات را دوباره باز کنید."


@require_POST
def payment_start(request, repair_code, purpose):
    if not getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        return _payment_start_current_tenant(request, repair_code, purpose)

    route, error = _payment_route_from_request(request, repair_code)
    if not route:
        messages.error(request, error or "مسیر پرداخت معتبر نیست.")
        return redirect("short_repair_status", code=repair_code)

    from django_tenants.utils import schema_context
    organization = route.get("organization")
    previous_organization = getattr(request, "organization", None)
    context_token = set_current_organization_id(getattr(organization, "id", None))
    try:
        with schema_context(route["schema_name"]):
            request.organization = organization
            return _payment_start_current_tenant(
                request,
                repair_code,
                purpose,
                expected_repair_id=route.get("repair_id"),
            )
    finally:
        request.organization = previous_organization
        reset_current_organization_id(context_token)


def _payment_start_current_tenant(request, repair_code, purpose, expected_repair_id=None):
    repair_qs = Repair.all_objects.select_related("device", "device__customer").filter(code=repair_code)
    if expected_repair_id:
        repair_qs = repair_qs.filter(pk=expected_repair_id)
    repair = get_object_or_404(repair_qs)
    organization_id = getattr(getattr(request, "organization", None), "id", None)
    if organization_id and repair.organization_id != organization_id:
        raise SuspiciousOperation("Repair payment route crossed the organization boundary")
    setting = PaymentGatewaySetting.all_objects.filter(
        organization_id=repair.organization_id,
        is_active=True,
        gateway=request.POST.get("gateway", ""),
    ).first()
    if not setting:
        messages.error(request, "درگاه انتخاب‌شده فعال نیست.")
    return redirect(_customer_portal_url(repair))


    if not setting.is_configured:
        messages.error(request, "اطلاعات پذیرنده این درگاه در پنل کامل نشده است.")
        return redirect(_customer_portal_url(repair))

    with transaction.atomic():
        invoice = Invoice.objects.select_for_update().filter(repair=repair).first()
        customer_request, _ = CustomerRepairRequest.objects.get_or_create(repair=repair, defaults={"organization_id": repair.organization_id})
        customer_request = CustomerRepairRequest.objects.select_for_update().get(pk=customer_request.pk)

        if purpose in {"invoice", "invoice_and_pickup"}:
            amount = _invoice_payable(invoice)
            allowed = (
                invoice is not None
                and amount > 0
                and repair.status == "done"
                and repair.repair_result == "success"
            )
            if purpose == "invoice_and_pickup":
                pickup_amount = _safe_money(customer_request.pickup_fee_amount)
                allowed = bool(
                    allowed
                    and customer_request.courier_requested
                    and customer_request.pickup_fee_policy == "customer"
                    and customer_request.pickup_fee_payment_status == "pending"
                    and pickup_amount > 0
                )
                amount += pickup_amount
            if not allowed:
                messages.error(request, "این قبض در حال حاضر مبلغ قابل پرداخت آنلاین ندارد.")
                return redirect(_customer_portal_url(repair))
        elif purpose == "pickup_fee":
            amount = _safe_money(customer_request.pickup_fee_amount)
            allowed = (
                customer_request.courier_requested
                and customer_request.pickup_fee_policy == "customer"
                and customer_request.pickup_fee_payment_status == "pending"
                and amount > 0
            )
            if not allowed:
                messages.error(request, "کرایه پیک این درخواست قابل پرداخت نیست یا قبلاً پرداخت شده است.")
                return redirect(_customer_portal_url(repair))
        else:
            return HttpResponseNotAllowed(["POST"])

        setup_cutoff = timezone.now() - timedelta(minutes=30)
        PaymentTransaction.objects.select_for_update().filter(
            repair=repair, purpose=purpose, status__in={"created", "pending"}, token="", created_at__lt=setup_cutoff
        ).update(status="expired", failure_message="مهلت شروع پرداخت پایان یافت.")
        pending = PaymentTransaction.objects.select_for_update().filter(
            repair=repair,
            purpose=purpose,
            status__in={"created", "pending"},
        ).order_by("-created_at").first()
        if pending:
            if pending.gateway_setting_id == setting.id and pending.token:
                return _resume_pending_payment(request, pending)
            messages.warning(request, "یک تراکنش پرداخت برای این مورد در حال بررسی است. برای جلوگیری از برداشت تکراری، همان تراکنش را پیگیری کنید و پرداخت جدید نسازید.")
            return redirect(_customer_portal_url(repair))

        payment = PaymentTransaction.objects.create(
            repair=repair,
            invoice=invoice,
            customer_request=customer_request,
            gateway_setting=setting,
            gateway_code=setting.gateway,
            purpose=purpose,
            amount_toman=amount,
        )
        PaymentCallbackRoute.objects.update_or_create(
            transaction_public_id=payment.public_id,
            defaults={"organization_id": payment.organization_id or repair.organization_id},
        )
    callback_path = reverse("payments:callback", kwargs={"transaction_id": payment.public_id})
    public_base = (
        getattr(settings, "PAYMENT_PUBLIC_SITE_URL", "")
        or getattr(settings, "PUBLIC_SITE_URL", "")
        or ""
    ).strip().rstrip("/")
    callback_url = f"{public_base}/{callback_path.lstrip('/')}" if public_base else request.build_absolute_uri(callback_path)
    if not setting.sandbox and not callback_url.lower().startswith("https://"):
        payment.status = "failed"
        payment.failure_message = "درگاه واقعی به callback امن HTTPS نیاز دارد."
        payment.save(update_fields=["status", "failure_message", "updated_at"])
        messages.error(request, "برای درگاه واقعی، سایت و آدرس بازگشت باید با HTTPS اجرا شود.")
        return redirect(_customer_portal_url(repair))

    try:
        result = start_payment(setting, payment, callback_url, repair.device.customer.phone)
    except GatewayError as exc:
        # Initiation can be uncertain when the PSP accepted the order but the
        # response was lost. Keep the tokenless row open briefly instead of
        # immediately allowing a duplicate payment.
        payment.failure_message = (exc.message or "شروع پرداخت قطعی نشد.")[:500]
        payment.response_payload = exc.raw if isinstance(exc.raw, dict) else {"raw": str(exc.raw or "")[:1000]}
        payment.save(update_fields=["failure_message", "response_payload", "updated_at"])
        messages.error(request, "شروع پرداخت قطعی نشد. برای جلوگیری از برداشت تکراری چند دقیقه بعد وضعیت را دوباره بررسی کنید.")
        return redirect(_customer_portal_url(repair))

    payment.status = "pending"
    payment.token = result.token[:300]
    payment.authority = result.token[:180] if setting.gateway == "zarinpal" else ""
    payment.request_payload = result.safe_request
    payment.response_payload = result.raw
    payment.save(
        update_fields=[
            "status",
            "token",
            "authority",
            "request_payload",
            "response_payload",
            "updated_at",
        ]
    )
    if result.form_action:
        return render(
            request,
            "billing/payment_redirect.html",
            {"payment": payment, "form_action": result.form_action, "form_fields": result.form_fields},
        )
    return redirect(result.redirect_url)


def _zarinpal_continue(request, authority, *, sandbox=False):
    """Render a first-party handoff so the browser sends the registered origin."""
    if not re.fullmatch(r"[A-Za-z0-9]{8,80}", str(authority or "")):
        raise Http404
    canonical_base = (
        getattr(settings, "PAYMENT_PUBLIC_SITE_URL", "")
        or getattr(settings, "PUBLIC_SITE_URL", "")
        or ""
    ).strip().rstrip("/")
    if canonical_base:
        from urllib.parse import urlparse

        canonical_host = (urlparse(canonical_base).hostname or "").lower()
        request_host = request.get_host().split(":", 1)[0].lower()
        if canonical_host and request_host != canonical_host:
            return HttpResponseRedirect(f"{canonical_base}{request.path}")
    payment_base = (
        "https://sandbox.zarinpal.com/pg/StartPay"
        if sandbox
        else settings.ZARINPAL_CHECKOUT_BASE_URL
    )
    from django.template.loader import get_template

    response = HttpResponse(
        get_template("billing/zarinpal_interstitial.html").render(
            {"target_url": f"{payment_base.rstrip('/')}/{authority}"}
        ),
        content_type="text/html; charset=utf-8",
    )
    response["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response["Cache-Control"] = "no-store, max-age=0"
    return response


@never_cache
@require_http_methods(["GET"])
def zarinpal_continue(request, authority):
    return _zarinpal_continue(request, authority, sandbox=False)


@never_cache
@require_http_methods(["GET"])
def zarinpal_sandbox_continue(request, authority):
    return _zarinpal_continue(request, authority, sandbox=True)


def _resolve_payment_callback_route(transaction_id):
    route = (
        PaymentCallbackRoute.objects.select_related("organization")
        .filter(transaction_public_id=transaction_id)
        .first()
    )
    if route:
        return route

    # Legacy compatibility can scan every tenant schema. Keep it opt-in because
    # an unauthenticated callback with a random UUID must not be able to trigger
    # O(number-of-tenants) database work in production.
    legacy_scan_enabled = getattr(settings, "PAYMENT_CALLBACK_LEGACY_SCAN_ENABLED", False)
    if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and legacy_scan_enabled:
        from django_tenants.utils import tenant_context

        organizations = Organization.objects.filter(status__in=["trial", "active"]).order_by("id")
        for organization in organizations.iterator(chunk_size=100):
            with tenant_context(organization):
                exists = PaymentTransaction.all_objects.filter(public_id=transaction_id).exists()
            if exists:
                route, _ = PaymentCallbackRoute.objects.update_or_create(
                    transaction_public_id=transaction_id,
                    defaults={"organization": organization},
                )
                route.organization = organization
                return route
        return None

    payment = PaymentTransaction.all_objects.filter(public_id=transaction_id).only("organization_id").first()
    if payment and payment.organization_id:
        route, _ = PaymentCallbackRoute.objects.update_or_create(
            transaction_public_id=transaction_id,
            defaults={"organization_id": payment.organization_id},
        )
        return route
    return None


@never_cache
@sensitive_post_parameters()
@csrf_exempt
@require_http_methods(["GET", "POST"])
def payment_callback(request, transaction_id):
    route = _resolve_payment_callback_route(transaction_id)
    if route is None:
        raise Http404("تراکنش پرداخت پیدا نشد.")
    context_token = set_current_organization_id(route.organization_id)
    try:
        if getattr(settings, "ENABLE_DJANGO_TENANTS", False):
            from django_tenants.utils import tenant_context

            with tenant_context(route.organization):
                return _payment_callback_for_tenant(request, transaction_id)
        return _payment_callback_for_tenant(request, transaction_id)
    finally:
        reset_current_organization_id(context_token)


def _payment_callback_for_tenant(request, transaction_id):
    payment = get_object_or_404(
        PaymentTransaction.all_objects.select_related(
            "repair",
            "repair__device",
            "repair__device__customer",
            "invoice",
            "customer_request",
            "gateway_setting",
        ),
        public_id=transaction_id,
    )
    payload = _callback_payload(request)
    if payment.status == "paid":
        return _render_callback(request, payment, success=True, replayed=True)
    payment.callback_payload = payload
    payment.save(update_fields=["callback_payload", "updated_at"])

    try:
        verified = verify_payment(payment.gateway_setting, payment, payload)
    except GatewayError as exc:
        # Network/PSP transport failure is an unknown result, not proof of a
        # failed payment. Keep the row pending to prevent a duplicate charge.
        with transaction.atomic():
            locked = PaymentTransaction.objects.select_for_update().get(pk=payment.pk)
            if locked.status != "paid":
                locked.failure_message = (exc.message or "نتیجه تراکنش هنوز قطعی نیست.")[:500]
                locked.response_payload = exc.raw if isinstance(exc.raw, dict) else {"raw": str(exc.raw or "")[:1000]}
                locked.save(update_fields=["failure_message", "response_payload", "updated_at"])
        payment.refresh_from_db()
        return _render_callback(request, payment, success=False)

    if not verified.success:
        with transaction.atomic():
            locked = PaymentTransaction.objects.select_for_update().get(pk=payment.pk)
            if locked.status != "paid":
                locked.status = "failed"
                locked.failure_message = (verified.message or "تراکنش توسط درگاه تایید نشد.")[:500]
                locked.response_payload = verified.raw or {}
                locked.verified_at = timezone.now()
                locked.save(
                    update_fields=["status", "failure_message", "response_payload", "verified_at", "updated_at"]
                )
        payment.refresh_from_db()
        return _render_callback(request, payment, success=False)

    try:
        with transaction.atomic():
            locked = PaymentTransaction.objects.select_for_update().select_related(
                "repair",
                "repair__device",
                "repair__device__customer",
                "gateway_setting",
            ).get(pk=payment.pk)
            if locked.invoice_id:
                locked.invoice = Invoice.objects.select_for_update().get(pk=locked.invoice_id)
            if locked.customer_request_id:
                locked.customer_request = CustomerRepairRequest.objects.select_for_update().get(pk=locked.customer_request_id)
            _finalize_success(locked, verified)
    except GatewayError as exc:
        # PSP verification succeeded but a business allocation step could not
        # finish. Preserve verification evidence for operator reconciliation.
        with transaction.atomic():
            locked = PaymentTransaction.objects.select_for_update().get(pk=payment.pk)
            if locked.status != "paid":
                locked.reference_id = str(verified.reference_id or locked.reference_id)[:180]
                locked.sale_reference_id = str(verified.sale_reference_id or locked.sale_reference_id)[:180]
                locked.card_pan = str(verified.card_pan or locked.card_pan)[:80]
                locked.response_payload = verified.raw or {}
                locked.verified_at = timezone.now()
                locked.failure_message = (exc.message or "پرداخت تأیید شد اما تخصیص مالی نیازمند بررسی است.")[:500]
                locked.save(update_fields=[
                    "reference_id", "sale_reference_id", "card_pan", "response_payload",
                    "verified_at", "failure_message", "updated_at",
                ])
        payment.refresh_from_db()
        return _render_callback(request, payment, success=False)

    payment.refresh_from_db()
    return _render_callback(request, payment, success=True)
