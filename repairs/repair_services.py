"""Repair notifications, validation, estimates, and presentation services.

Generated from the former monolithic ``repairs.views`` module.
"""
import json
import logging

from django.db import transaction
from django.utils import timezone

from .sms_templates import global_sms_template_context
from .sms_catalog import sms_event_enabled_for_customer


from .view_support import *
from .imei_views import *


def sync_outsource_target_result(repair, result, amount=0):
    from decimal import Decimal
    from django.utils import timezone
    from saas.models import WorkshopOutsourceJob
    from django.db import transaction
    from saas.services import public_schema_context

    if result not in {"success", "failed", "no_action"}:
        return None
    amount = Decimal(str(amount or 0)).quantize(Decimal("0.01")) if result == "success" else Decimal("0")
    # Keep the shared job lock valid even when a caller lacks an outer atomic block.
    with public_schema_context(), transaction.atomic():
        job = WorkshopOutsourceJob.objects.select_for_update().filter(
            target_repair_id=repair.pk, target_organization_id=repair.organization_id, status="working"
        ).first()
        if not job:
            return None
        if result == "success" and amount <= 0:
            return False
        job.target_result = result
        job.target_cost_toman = amount
        job.target_note = WorkshopOutsourceJob._redact_shared_text(
            repair.result_note or "نتیجه از فرایند استاندارد تعمیرگاه مقصد ثبت شد.", max_length=3000
        )
        job.status = "ready"
        job.ready_at = timezone.now()
        job.save(update_fields=["target_result", "target_cost_toman", "target_note", "status", "ready_at", "updated_at"])
    return True

logger = logging.getLogger(__name__)

def notify_ready_for_delivery(request, repair, *, include_price=False):
    """Queue a ready-for-delivery SMS respecting the operator price choice."""
    link = customer_review_url(request, repair)
    template_code = ready_for_delivery_sms_template_code(repair, include_price=include_price)
    queued = queue_sms_from_template(
        request, repair, template_code, kind="custom_sms", force=True,
        context_extra={
            "current_status": repair.get_status_display(),
            "repair_result_note": repair.result_note or "",
        },
    )
    if queued and repair.repair_result in {"failed", "no_action"}:
        queue_sms_from_template(request, repair, "repair_failed_auction", kind="repair_failed_auction", force=True)
    return link if queued else ""

def default_warranty_plan():
    plan = WarrantyPlan.objects.filter(is_default=True, is_active=True).order_by("id").first()
    if plan:
        return plan
    plan = WarrantyPlan.objects.filter(is_active=True).order_by("id").first()
    if plan:
        return plan
    # In older tenant migrations, a global unique title could already exist outside
    # the current tenant scope. Use all_objects before creating to avoid duplicate-key
    # crashes during delivery.
    existing = WarrantyPlan.all_objects.filter(title="گارانتی پیش‌فرض تعمیرات").order_by("id").first()
    if existing:
        changed = []
        if not existing.is_active:
            existing.is_active = True
            changed.append("is_active")
        if not existing.is_default:
            existing.is_default = True
            changed.append("is_default")
        if changed:
            existing.save(update_fields=changed + ["updated_at"])
        return existing
    workshop = WorkshopProfile.current()
    duration = int(getattr(workshop, "return_grace_days", 7) or 7)
    terms = (workshop.warranty_terms or "گارانتی فقط شامل همان تعمیر انجام‌شده است و شامل ضربه، آب‌خوردگی، نوسان برق، دستکاری و ایراد جدید نمی‌شود.").strip()
    return WarrantyPlan.objects.create(
        title="گارانتی پیش‌فرض تعمیرات",
        duration_days=max(duration, 7),
        coverage_kind="service",
        terms=terms,
        is_default=True,
        is_active=True,
    )

def repair_covered_items_text(repair):
    items = []
    for item in repair.issue_costs.all():
        if item.is_done:
            title = item.title or item.part_name or "آیتم تعمیر"
            if item.part_name:
                title = f"{title} / قطعه: {item.part_name}"
            items.append(title)
    return "\n".join(items) or (repair.problem or "تعمیر ثبت‌شده")

def issue_warranty_for_repair(repair):
    """Return an explicitly issued warranty without creating one at delivery."""
    existing = RepairWarranty.objects.filter(repair=repair).first()
    return existing

def explicitly_issue_warranty(repair, plan):
    """Issue the selected active warranty plan for a repair."""
    existing = RepairWarranty.objects.filter(repair=repair).first()
    if existing:
        return existing, False
    if not plan or not getattr(plan, "is_active", False):
        return None, False
    start = timezone.localdate()
    warranty = RepairWarranty.objects.create(
        repair=repair,
        plan=plan,
        start_date=start,
        end_date=start + timedelta(days=int(plan.duration_days or 0)),
        covered_items=repair_covered_items_text(repair),
        terms_snapshot=plan.terms,
        exclusions_snapshot=plan.exclusions,
        status="active",
    )
    return warranty, True

def explicitly_issue_default_warranty(repair):
    """Backward-compatible wrapper for older workflow forms."""
    return explicitly_issue_warranty(repair, default_warranty_plan())

def sms_context_for_repair(request, repair, warranty=None, amount_due=None):
    customer = repair.device.customer
    invoice = Invoice.objects.filter(repair=repair).first()
    if amount_due is None:
        amount_due = invoice_amounts(invoice, repair)["payable"] if invoice else Decimal("0")
    warranty = warranty or RepairWarranty.objects.filter(repair=repair).first()
    device_name = " ".join(x for x in [repair.device.brand, getattr(repair.device, "marketing_name", "") or repair.device.model] if x).strip()
    workshop = WorkshopProfile.current()
    workshop_phone = (workshop.support_phone or workshop.mobile or workshop.phone or "").strip()
    auction_link = request.build_absolute_uri(f"{reverse("public_auctions")}?sell=1&repair_code={repair.code}") if request else ""
    payment_link = ""
    organization = getattr(repair, "organization", None) or getattr(request, "organization", None)
    if request and organization:
        from saas.models import PersonalPaymentLink
        public_payment = PersonalPaymentLink.objects.filter(organization=organization, is_active=True).first()
        if public_payment:
            payment_link = request.build_absolute_uri(reverse("personal_payment_page", kwargs={"public_id": public_payment.public_id}))
    return {
        "site_name": "ایران فیکسیت",
        "customer_name": (customer.name or "مشتری").strip() or "مشتری",
        "phone": customer.phone or "",
        "customer_phone": customer.phone or "",
        "workshop_phone": workshop_phone,
        "contact_phone": workshop_phone,
        "repair_code": repair.code or str(repair.id),
        "device": device_name or "دستگاه",
        "device_name": device_name or "دستگاه",
        "device_brand": repair.device.brand or "",
        "device_model": getattr(repair.device, "marketing_name", "") or repair.device.model or "",
        "repair_result": repair.get_status_display() if getattr(repair, "status", None) else "",
        "repair_result_note": getattr(repair, "result_note", "") or "",
        "amount_due": money_display(amount_due),
        "amount": money_display(amount_due),
        "balance": money_display(amount_due),
        "estimated_customer_cost": money_display(getattr(repair, "estimated_customer_cost", 0)),
        "payment_amount": "",
        "tracking_code": "",
        "payment_date": "",
        "warranty_code": warranty.code if warranty else "-",
        "warranty_end": format_jalali_date(warranty.end_date) if warranty else "-",
        "warranty_duration": f"{warranty.plan.duration_days} روز" if warranty and warranty.plan_id else "-",
        "days_remaining": warranty.days_remaining if warranty else 0,
        "short_link": customer_review_path(repair),
        "online_link": customer_review_url(request, repair),
        "auction_link": auction_link,
        "workshop_name": workshop.brand_name or workshop.name,
        "workshop_address": workshop.address or "",
        "repairshop_name": workshop.brand_name or workshop.name,
        "payment_link": payment_link,
        "verification_code": "",
        "reset_code": "",
        "expires_minutes": "",
        "check_number": "",
        "check_amount": "",
        "check_due_date": "",
        "check_owner": "",
        "check_return_reason": "",
        "previous_balance": "0",
        "current_invoice_amount": "0",
        "total_account_amount": "0",
        "coordination_reason": getattr(repair, "result_note", "") or "",
        "theft_link": "",
        "courier_link": "",
        "days": "",
    }

def queue_sms_from_template(request, repair, template_code, kind=None, warranty=None, recipient=None, force=False, context_extra=None, required=False):
    # Required operational events (such as referral handoff) still require an
    # active central template, but cannot be silently disabled per-workshop.
    if (
        template_code == "repair_received"
        and repair_problem_meta(repair).get("نوع قبض") == "فقط چاپی"
    ):
        return None
    ensure_default_sms_templates()
    # Enqueueing must never re-save a configured template using seed defaults:
    # doing so silently re-enabled disabled events, discarded service pattern
    # IDs and reset the admin's platform/tenant control policy.
    with global_sms_template_context():
        template = SmsTemplate.all_objects.filter(organization__isnull=True, code=template_code).first()
    if not template:
        return None
    if not template.is_active and not (force and template_code == "card_transfer_account"):
        template = None
    if not template:
        return None
    organization = getattr(repair, "organization", None) or getattr(request, "organization", None)
    preference = None
    if organization:
        preference = SmsScenarioPreference.all_objects.filter(
            organization=organization, scenario_code=template_code
        ).first()
    # Each global template declares who owns the switch. Tenant-controlled
    # scenarios must stay off even when an old workflow passes ``force=True``.
    # Platform-controlled scenarios intentionally ignore workshop preferences.
    platform_controlled = (
        getattr(template, "control_policy", "tenant") == "platform"
        and template_code != "customer_survey_invite"
    )
    if not platform_controlled and not required:
        # Force requests may bypass an automatic-send schedule (e.g. the user
        # explicitly pressed "send"), but they may not bypass the workshop's
        # event opt-out. A missing preference inherits the platform default.
        tenant_enabled = preference.is_enabled if preference else template.send_automatically
        if not sms_event_enabled_for_customer(tenant_enabled):
            return None
    automatic_enabled = template.send_automatically if platform_controlled else (
        preference.send_automatically if preference else template.send_automatically
    )
    if not required and not force and not automatic_enabled and template_code not in {"delivered_warranty"}:
        return None
    effective_mode = template.send_mode
    effective_pattern_code = template.pattern_code
    if preference and not platform_controlled and not required and template_code != "card_transfer_account":
        if preference.send_mode in {"text", "pattern"}:
            effective_mode = preference.send_mode
        if preference.pattern_code_override:
            effective_pattern_code = preference.pattern_code_override
    # Account details are controlled centrally. If the superadmin configured a
    # valid service-pattern code, use it; otherwise fall back to a normal text
    # SMS instead of failing the manual send action. Legacy tenant overrides are
    # deliberately ignored for this security-sensitive scenario.
    if template_code == "card_transfer_account" and effective_mode == "pattern" and not effective_pattern_code:
        effective_mode = "text"
    if effective_mode == "pattern" and not effective_pattern_code:
        return None
    ctx = sms_context_for_repair(request, repair, warranty=warranty)
    if context_extra:
        ctx.update({key: value for key, value in context_extra.items() if key in SMS_ALLOWED_VARIABLES})
    recipient = recipient or ctx.get("phone") or repair.device.customer.phone
    try:
        body = render_sms_body(template, ctx)
    except ValueError:
        return None
    ordered_variables = sms_pattern_variable_order(template.body) if effective_mode == "pattern" else []
    pattern_params = {name: str(ctx.get(name, "")) for name in ordered_variables}
    notification = RepairNotification.objects.create(
        repair=repair,
        kind=kind or ("custom_sms" if template_code == "custom" else template_code if template_code in dict(RepairNotification.KIND) else "custom_sms"),
        channel="sms",
        recipient=recipient,
        message=body,
        link=ctx.get("online_link", "") or ctx.get("short_link", ""),
        template_code=template_code,
        send_mode=effective_mode,
        pattern_code=effective_pattern_code if effective_mode == "pattern" else "",
        pattern_params=pattern_params if effective_mode == "pattern" else {},
        delivery_status="queued",
        is_sent=False,
    )
    if template_code in {"repair_received", "repair_received_multi"}:
        # Repair receipts use a two-minute-critical shared service pattern.
        # Persist the outbox row in the request transaction, then submit it to
        # the configured provider immediately after commit instead of waiting
        # for the periodic worker (normally 30 seconds).
        transaction.on_commit(lambda notification_id=notification.pk: _send_urgent_repair_sms(notification_id))
    return notification


def _send_urgent_repair_sms(notification_id):
    """Submit one committed intake SMS once, without synchronous balance calls."""
    try:
        claimed = RepairNotification.all_objects.filter(
            pk=notification_id,
            channel="sms",
            delivery_status="queued",
            is_sent=False,
        ).update(
            delivery_status="submitted",
            manual_note="ارسال فوری به سرویس پیامک در حال انجام است.",
            error_message="SMS_SEND_IN_PROGRESS",
        )
        if not claimed:
            return
        notification = (
            RepairNotification.all_objects.select_related("repair")
            .filter(pk=notification_id).first()
        )
        if notification is None:
            return

        try:
            provider = SmsProviderSetting.current()
            result = send_sms(
                provider,
                notification.recipient,
                notification.message,
                refresh_balance=False,
                pattern_code=notification.pattern_code if notification.send_mode == "pattern" else "",
                pattern_params=notification.pattern_params if notification.send_mode == "pattern" else None,
                organization=getattr(notification.repair, "organization", None),
                charge_wallet=False,
            )
        except Exception as exc:
            notification.manual_note = "نتیجه ارسال فوری نامشخص است؛ پیش از ارسال مجدد وضعیت مکس‌اس‌ام‌اس بررسی شود."
            notification.error_message = "SMS_SEND_OUTCOME_UNKNOWN"
            notification.save(update_fields=["manual_note", "error_message"])
            logger.warning("Urgent intake SMS outcome unknown: notification=%s error_type=%s", notification.pk, type(exc).__name__)
            return

        now = timezone.now()
        if result.success:
            notification.delivery_status = "submitted"
            notification.is_sent = False
            notification.sent_at = now
            notification.failed_at = None
            notification.provider_message_id = (result.message_id or "")[:120]
            notification.provider_cost_toman = result.provider_cost_toman or 0
            notification.provider_balance_before = result.balance_before
            notification.provider_balance_after = result.balance
            notification.provider_balance_unit = result.balance_unit or ""
            notification.provider_status_checked_at = None
            notification.manual_note = "پترن بلافاصله به سرویس پیامک ارسال شد؛ تأیید تحویل در پس‌زمینه بررسی می‌شود."
            notification.error_message = ""
            notification.save(update_fields=[
                "delivery_status", "is_sent", "sent_at", "failed_at", "provider_message_id",
                "provider_cost_toman", "provider_balance_before", "provider_balance_after",
                "provider_balance_unit", "provider_status_checked_at", "manual_note", "error_message",
            ])
            if not result.dry_run:
                from repairs.sms_reconciliation import charge_accepted_notification
                charge_accepted_notification(notification)
        elif "ارتباط با سرویس پیامک برقرار نشد" in (result.error or ""):
            # A network timeout may happen after the provider accepted the SMS.
            # Keep it out of automatic retries to avoid sending the OTP twice.
            notification.delivery_status = "submitted"
            notification.is_sent = False
            notification.sent_at = now
            notification.manual_note = "نتیجه ارسال نامشخص است؛ پیش از ارسال مجدد وضعیت مکس‌اس‌ام‌اس بررسی شود."
            notification.error_message = "SMS_SEND_OUTCOME_UNKNOWN"
            notification.save(update_fields=["delivery_status", "is_sent", "sent_at", "manual_note", "error_message"])
        else:
            notification.delivery_status = "failed"
            notification.is_sent = False
            notification.failed_at = now
            notification.error_message = (result.error or "ارسال پیامک ناموفق بود")[:300]
            notification.manual_note = "ارسال فوری ناموفق؛ از صندوق پیامک پس از بررسی تنظیمات ارسال مجدد کنید."
            notification.save(update_fields=["delivery_status", "is_sent", "failed_at", "error_message", "manual_note"])
    except Exception:
        # The repair intake is already committed. A queue/recording error must
        # not make the customer-facing acceptance appear to have rolled back.
        logger.exception("Could not submit urgent repair receipt SMS: notification=%s", notification_id)

def queue_workshop_information_sms(request, recipient):
    """Queue the workshop contact card for a manually entered mobile number."""
    organization = getattr(request, "organization", None)
    if not organization:
        return None
    ensure_default_sms_templates()
    with global_sms_template_context():
        template = SmsTemplate.all_objects.filter(
            organization__isnull=True, code="workshop_information_customer",
        ).first()
    if not template or not template.is_active:
        return None
    preference = SmsScenarioPreference.all_objects.filter(
        organization=organization, scenario_code="workshop_information_customer",
    ).first()
    platform_controlled = getattr(template, "control_policy", "tenant") == "platform"
    if not platform_controlled and not (preference.is_enabled if preference else template.send_automatically):
        return None
    if template.send_mode == "pattern" and not template.pattern_code:
        return None

    from customers.models import Customer
    from .sms_templates import render_sms_body, sms_pattern_variable_order
    workshop = WorkshopProfile.current()
    customer = Customer.all_objects.filter(
        organization_id=organization.pk, phone=recipient,
    ).only("name").first()
    workshop_phone = (workshop.support_phone or workshop.mobile or workshop.phone or "").strip()
    context = {
        "customer_name": (customer.name if customer else "مشتری") or "مشتری",
        "phone": recipient,
        "customer_phone": recipient,
        "workshop_name": workshop.brand_name or workshop.name,
        "workshop_address": workshop.address or "",
        "workshop_phone": workshop_phone,
        "contact_phone": workshop_phone,
        "repair_code": "",
        "short_link": "",
    }
    try:
        body = render_sms_body(template, context)
    except ValueError:
        return None
    pattern_variables = sms_pattern_variable_order(template.body) if template.send_mode == "pattern" else []
    return RepairNotification.objects.create(
        organization=organization,
        repair=None,
        kind="custom_sms",
        channel="sms",
        recipient=recipient,
        message=body,
        template_code="workshop_information_customer",
        send_mode=template.send_mode,
        pattern_code=template.pattern_code if template.send_mode == "pattern" else "",
        pattern_params={name: str(context.get(name, "") or "") for name in pattern_variables},
        delivery_status="queued",
        is_sent=False,
    )


def queue_generic_status_sms(request, repair, *, include_price=False):
    return queue_sms_from_template(
        request,
        repair,
        "repair_status_changed_with_amount" if include_price else "repair_status_changed",
        kind="custom_sms",
        force=True,
        context_extra={"current_status": repair.get_status_display()},
    )


def delivery_account_summary_values(repair, invoice=None):
    invoice = invoice or Invoice.objects.filter(repair=repair).first()
    customer = repair.device.customer
    current_amount = Decimal("0")
    current_outstanding = Decimal("0")
    if invoice:
        current_amount = max_zero(safe_money(invoice.total_cost) - safe_money(invoice.discount_amount))
        current_outstanding = invoice_amounts(invoice, repair)["payable"] if not invoice.is_paid else Decimal("0")
    all_debt = customer_debt_amount(customer)
    previous_balance = max_zero(all_debt - current_outstanding)
    return {
        "previous_balance": money_display(previous_balance),
        "current_invoice_amount": money_display(current_amount),
        "total_account_amount": money_display(previous_balance + current_amount),
    }

def queue_delivery_account_summary(request, repair, invoice=None, *, force=True):
    return queue_sms_from_template(
        request, repair, "delivery_account_summary", kind="custom_sms", force=force,
        context_extra=delivery_account_summary_values(repair, invoice),
    )

def queue_delivery_completion_sms(request, repair, invoice=None, *, force=True):
    """Queue the delivery message using money actually received, not debt."""
    invoice = invoice or Invoice.objects.filter(repair=repair).first()
    customer = repair.device.customer
    # Deposits and payments are posted receipts. The invoice remainder and
    # credit_amount represent unpaid debt, so neither belongs in this SMS.
    received_amount = (
        max_zero(
            safe_money(getattr(invoice, "deposit_amount", 0))
            + safe_money(getattr(invoice, "paid_amount", 0))
        )
        if invoice else Decimal("0")
    )
    if customer.is_colleague:
        template_code = "delivery_colleague_with_amount" if received_amount > 0 else "delivery_colleague_without_amount"
    elif received_amount > 0:
        template_code = "delivery_customer_with_amount"
    else:
        template_code = "delivery_customer_without_amount"
    return queue_sms_from_template(
        request,
        repair,
        template_code,
        kind="custom_sms",
        force=force,
        context_extra={
            "delivery_amount": money_display(received_amount),
            # The live customer delivery pattern historically uses
            # %payment_amount%; keep it aligned with the same receipt total.
            "payment_amount": money_display(received_amount),
            "amount": money_display(received_amount),
            "amount_due": money_display(received_amount),
            "colleague_name": customer.name,
            "recipient_name": customer.name,
        },
    )

def queue_account_settled_sms(request, repair, invoice=None):
    invoice = invoice or Invoice.objects.filter(repair=repair).first()
    if (
        not invoice
        or not invoice.is_paid
        or not getattr(getattr(getattr(repair, "device", None), "customer", None), "is_colleague", False)
    ):
        return None
    if RepairNotification.objects.filter(repair=repair, template_code="account_settled").exists():
        return None
    return queue_sms_from_template(
        request,
        repair,
        "account_settled",
        kind="account_settled",
        force=True,
        context_extra={"settlement_date": format_jalali_date(invoice.paid_at or timezone.now())},
    )

def send_or_mark_sms(notification, manual_note=""):
    # Claim only a never-submitted queue row. A row with a provider ID, charge,
    # or refund must be retried as a new notification to preserve SMS idempotency.
    claimed = RepairNotification.all_objects.filter(
        pk=notification.pk,
        channel="sms",
        delivery_status="queued",
        is_sent=False,
        provider_message_id="",
        wallet_charged_at__isnull=True,
        wallet_refunded_at__isnull=True,
    ).update(delivery_status="submitted", sent_at=timezone.now(), error_message="")
    if not claimed:
        return False, "این پیامک قبلاً ارسال یا پردازش شده است؛ برای تلاش دوباره، رکورد ارسال مجدد تازه بسازید."
    notification.refresh_from_db()
    provider = SmsProviderSetting.current()
    if provider.provider == "manual":
        notification.delivery_status = "manual_done"
        notification.is_sent = True
        notification.sent_at = timezone.now()
        notification.manual_note = manual_note or "ثبت ارسال دستی"
        notification.error_message = ""
        notification.save(update_fields=["delivery_status", "is_sent", "sent_at", "manual_note", "error_message"])
        return True, notification.manual_note

    result = send_sms(
        provider,
        notification.recipient,
        notification.message,
        refresh_balance=False,
        pattern_code=notification.pattern_code if notification.send_mode == "pattern" else "",
        pattern_params=notification.pattern_params if notification.send_mode == "pattern" else None,
        organization=(getattr(notification.repair, "organization", None) or notification.organization),
        charge_wallet=False,
    )
    if result.success:
        notification.delivery_status = "sent" if result.dry_run else "submitted"
        notification.is_sent = bool(result.dry_run)
        notification.sent_at = timezone.now()
        notification.failed_at = None
        notification.provider_message_id = result.message_id[:120]
        notification.provider_cost_toman = result.provider_cost_toman
        notification.provider_balance_before = result.balance_before
        notification.provider_balance_after = result.balance
        notification.provider_balance_unit = result.balance_unit
        notification.provider_status_checked_at = timezone.now() if result.dry_run else None
        notification.manual_note = "ارسال تست؛ پیامک واقعی ارسال نشد." if result.dry_run else (manual_note or "در انتظار بررسی وضعیت سرویس‌دهنده پس از ۳۰ ثانیه")
        notification.error_message = ""
        notification.save(update_fields=[
            "delivery_status", "is_sent", "sent_at", "failed_at",
            "provider_message_id", "provider_cost_toman",
            "provider_balance_before", "provider_balance_after",
            "provider_balance_unit", "provider_status_checked_at",
            "manual_note", "error_message",
        ])
        if not result.dry_run:
            from repairs.sms_reconciliation import charge_accepted_notification
            charge_accepted_notification(notification)
        balance_note = ""
        if result.balance is not None:
            unit = "پیامک" if result.balance_unit == "sms" else "ریال" if result.balance_unit == "rial" else "تومان"
            balance_note = f" | موجودی: {money_display(result.balance)} {unit}"
        if result.dry_run:
            return True, f"ارسال آزمایشی ثبت شد{balance_note}"
        return True, f"درخواست ارسال ثبت شد؛ نتیجه تا حدود ۳۰ ثانیه با سرویس‌دهنده تطبیق می‌شود{balance_note}"

    notification.delivery_status = "failed"
    notification.is_sent = False
    notification.failed_at = timezone.now()
    notification.error_message = result.error[:300]
    notification.save(update_fields=["delivery_status", "is_sent", "failed_at", "error_message"])
    return False, notification.error_message

def jalali_today_offset(days=0):
    value = timezone.localtime(timezone.now()) + timedelta(days=days)
    return format_jalali_date(value)

def pickup_time_slots():
    slots = []
    for hour in range(9, 22):
        slots.append(f"{hour:02d}:00".translate(EN_TO_PERSIAN_DIGITS))
        if hour < 21:
            slots.append(f"{hour:02d}:30".translate(EN_TO_PERSIAN_DIGITS))
    return slots

def issue_price_lookup(request):
    issue = (request.GET.get("issue") or "").strip()
    if not issue:
        return JsonResponse({"available": False, "price": 0, "count": 0})
    invoices = (
        Invoice.objects.filter(repair__problem__icontains=issue)
        .select_related("repair")
        .order_by("-repair__created_at", "-id")
    )
    last_invoice = invoices.first()
    if not last_invoice:
        return JsonResponse({"available": False, "price": 0, "count": 0, "issue": issue})
    return JsonResponse(
        {
            "available": True,
            "price": int(last_invoice.total_cost),
            "count": invoices.count(),
            "issue": issue,
            "repair_code": last_invoice.repair.code or "",
        }
    )

def repair_estimate_suggestion(request):
    """Local, history-based repair price estimation.
    It never calls external APIs; it looks at paid/created invoices in this database and scores
    matches by TAC, brand, model and issue similarity.
    """
    brand = (request.GET.get("brand") or "").strip()
    model = (request.GET.get("model") or "").strip()
    imei = only_digits(request.GET.get("imei"))
    tac = imei[:8] if len(imei) >= 8 and imei != "000000000000000" else ""
    issues = split_issue_titles(request.GET.get("issues") or "")

    if issues and (brand or model):
        try:
            from saas.analytics.catalog import resolve_catalog_item
            from saas.analytics.pricing import smart_repair_price_estimate

            canonical_brand = resolve_catalog_item("device_brand", brand).item if brand else None
            canonical_model = resolve_catalog_item(
                "device_model", model, parent_name=brand, technical_name=model
            ).item
            organization = getattr(request, "organization", None)
            province = (getattr(organization, "province", "") or "").strip()
            city = (getattr(organization, "city", "") or "").strip()
            central_estimates = []
            if canonical_model or canonical_brand:
                for issue_title in issues:
                    canonical_issue = resolve_catalog_item("customer_issue", issue_title).item
                    if not canonical_issue:
                        central_estimates.append((issue_title, {"available": False, "reason": "issue_not_in_catalog"}))
                        continue
                    estimate = smart_repair_price_estimate(
                        brand=str(canonical_brand.canonical_id) if canonical_brand else None,
                        model=str(canonical_model.canonical_id),
                        issue=str(canonical_issue.canonical_id),
                        province=province,
                        city=city,
                        minimum_sample=3,
                        require_model_issue=False,
                    )
                    central_estimates.append((issue_title, estimate))

            if central_estimates:
                available_estimates = [(title, estimate) for title, estimate in central_estimates if estimate.get("available")]
                missing_issues = [title for title, estimate in central_estimates if not estimate.get("available")]
                complete = len(available_estimates) == len(issues)
                suggested = sum(int(row[1]["suggested"] or 0) for row in available_estimates)
                low = sum(int(row[1]["min"] or 0) for row in available_estimates)
                high = sum(int(row[1]["max"] or 0) for row in available_estimates)
                confidence_score = round(
                    sum(int(row[1].get("confidence_score") or 0) for row in available_estimates)
                    / len(available_estimates)
                ) if available_estimates else 0
                confidence = "بالا" if confidence_score >= 78 else ("متوسط" if confidence_score >= 52 else "کم")
                outliers_removed = sum(int(row[1].get("outliers_removed") or 0) for row in available_estimates)
                total_count = sum(int(row[1].get("count") or 0) for row in available_estimates)
                per_issue = [
                    {
                        "issue": issue_title,
                        "available": bool(est.get("available")),
                        "suggested": int(est.get("suggested") or 0),
                        "min": int(est.get("min") or 0),
                        "max": int(est.get("max") or 0),
                        "count": int(est.get("count") or 0),
                        "confidence_score": int(est.get("confidence_score") or 0),
                        "trend_adjustment_percent": int(est.get("trend_adjustment_percent") or 0),
                        "market_trend_percent": int(est.get("market_trend_percent") or 0),
                        "source": est.get("source") or "",
                    }
                    for issue_title, est in central_estimates
                ]
                return JsonResponse({
                    "available": bool(available_estimates),
                    "complete": complete,
                    "missing_issues": missing_issues,
                    "suggested": suggested,
                    "min": low,
                    "max": high,
                    "median": suggested,
                    "p20": low,
                    "p80": high,
                    "count": total_count,
                    "confidence": confidence,
                    "confidence_score": confidence_score,
                    "source": "موتور هوشمند قیمت مرکزی IranFixit",
                    "method": "robust_hierarchical_v2",
                    "outliers_removed": outliers_removed,
                    "trend_adjusted_count": sum(1 for _, est in available_estimates if est.get("trend_available")),
                    "per_issue": per_issue,
                    "examples": [],
                    "message": (
                        f"برآورد هوشمند {len(central_estimates)} عیب بر پایه میانه مقاوم، "
                        f"حذف داده‌های پرت، تعدیل نمونه کم و روند زمانی بازار؛ امتیاز اطمینان {confidence_score} از ۱۰۰"
                    ),
                })
        except Exception:
            logger.exception("Exact model-and-issue repair estimate failed")

    # Do not silently broaden an intake estimate to unrelated or text-similar prices.
    return JsonResponse({
        "available": False,
        "suggested": 0,
        "min": 0,
        "max": 0,
        "count": 0,
        "source": "بدون سابقه دقیق",
        "message": "برای همین برند، مدل و عیب سابقهٔ دقیق کافی پیدا نشد؛ مبلغ را بر اساس بررسی تعمیرکار وارد کنید.",
    })

    base = Invoice.objects.filter(total_cost__gt=0).select_related("repair", "repair__device")

    def qs_any_issue(qs):
        if not issues:
            return qs
        condition = Q()
        for issue in issues:
            if issue:
                condition |= Q(repair__problem__icontains=issue)
        return qs.filter(condition) if condition else qs

    candidates = []
    if brand and model and issues:
        candidates.append(("برند، مدل و عیب مشابه", qs_any_issue(base.filter(repair__device__brand__icontains=brand, repair__device__model__icontains=model))))
    if model and issues:
        candidates.append(("مدل و عیب مشابه", qs_any_issue(base.filter(repair__device__model__icontains=model))))
    if brand and model:
        candidates.append(("برند و مدل مشابه", base.filter(repair__device__brand__icontains=brand, repair__device__model__icontains=model)))
    if tac and issues:
        candidates.append(("TAC و عیب مشابه", qs_any_issue(base.filter(repair__device__imei__startswith=tac))))
    if brand and issues:
        candidates.append(("برند و عیب مشابه", qs_any_issue(base.filter(repair__device__brand__icontains=brand))))
    if issues:
        candidates.append(("عیب مشابه", qs_any_issue(base)))
    if tac:
        candidates.append(("TAC مشابه", base.filter(repair__device__imei__startswith=tac)))
    if model:
        candidates.append(("مدل مشابه", base.filter(repair__device__model__icontains=model)))
    if brand:
        candidates.append(("برند مشابه", base.filter(repair__device__brand__icontains=brand)))

    chosen_label = ""
    chosen_qs = None
    for label, qs in candidates:
        if qs.exists():
            chosen_label = label
            chosen_qs = qs.order_by("-repair__created_at", "-id")
            break

    if not chosen_qs:
        return JsonResponse({
            "available": False,
            "suggested": 0,
            "min": 0,
            "max": 0,
            "count": 0,
            "source": "بدون سابقه کافی",
            "message": "در سوابق داخلی برای این ترکیب برند، مدل و عیب قیمت قابل اتکا پیدا نشد. مبلغ را دستی وارد کنید.",
        })

    sample = list(chosen_qs.values_list("total_cost", flat=True)[:30])
    amounts = sorted(int(x or 0) for x in sample if x and int(x) > 0)
    count = chosen_qs.count()
    if not amounts:
        return JsonResponse({"available": False, "suggested": 0, "count": 0, "source": chosen_label})
    if len(amounts) >= 3:
        suggested = amounts[len(amounts)//2]
    else:
        suggested = int(sum(amounts) / len(amounts))
    examples = []
    for inv in chosen_qs[:5]:
        examples.append({
            "code": inv.repair.code or "",
            "brand": getattr(inv.repair.device, "brand", "") or "",
            "model": getattr(inv.repair.device, "model", "") or "",
            "amount": int(inv.total_cost or 0),
        })
    confidence = "بالا" if count >= 5 and (brand or model) and issues else ("متوسط" if count >= 3 else "کم")
    return JsonResponse({
        "available": True,
        "suggested": suggested,
        "min": min(amounts),
        "max": max(amounts),
        "count": count,
        "source": chosen_label,
        "confidence": confidence,
        "examples": examples,
        "message": f"بر اساس {count} سابقه داخلی با اولویت برند، مدل و عیب‌های مشابه ({chosen_label})",
    })

SERIAL_DEVICE_TYPE_KEYS = ("لپتاپ", "لپ تاپ", "لپ‌تاپ", "گجت", "کجت", "laptop", "notebook", "gadget")


def device_type_key(value):
    """Normalize catalog/intake device-type labels for reliable comparison."""
    return normalize_device_type_key(normalize_digits(value or ""))


def device_uses_serial_number(value):
    text = str(value or "").strip().casefold().replace("\u200c", " ").replace("-", " ")
    compact = re.sub(r"\s+", "", text)
    return any(re.sub(r"\s+", "", key.casefold().replace("-", " ")) in compact for key in SERIAL_DEVICE_TYPE_KEYS)


def normalize_serial_number(value):
    raw = normalize_digits(value or "").strip().upper()
    raw = re.sub(r"\s+", "", raw)
    return raw[:120]


def valid_serial_number(value):
    serial = normalize_serial_number(value)
    return bool(re.fullmatch(r"[A-Z0-9._:/-]{3,120}", serial))


def validate_repair_payload(post_data):
    errors = {}
    phone = normalize_phone(post_data.get("phone"))
    name = (post_data.get("customer_name") or "").strip()
    issue = (post_data.get("reported_issue") or "").strip()
    repair_type = (post_data.get("repair_type") or "").strip()
    serial_mode = device_uses_serial_number(repair_type)
    serial_number = normalize_serial_number(post_data.get("serial_number")) if serial_mode else ""
    if serial_mode:
        requested_imei = ""
        imei_validation = None
        imei = ""
    else:
        requested_imei = IMEI_OFF_VALUE if post_data.get("imei_unavailable") == "on" else post_data.get("imei")
        imei_validation = validate_imei(requested_imei)
        imei = imei_validation.imei
    is_colleague = post_data.get("is_colleague") == "on"
    estimate = normalize_money(post_data.get("estimate"))
    receipt_operator = (post_data.get("receipt_operator") or "").strip()
    accepted_at = (post_data.get("accepted_at") or "").strip()
    device_model = (post_data.get("device_model") or "").strip()
    manual_model = post_data.get("manual_model") == "1"

    device_brand = (post_data.get("device_brand") or "").strip()
    imei_source = "manual" if serial_mode else (post_data.get("imei_source") or "").strip()
    detection_payload = None if serial_mode else load_imei_detection_token(
        post_data.get("imei_detection_token"),
        expected_imei=imei,
    )
    with public_schema_context():
        catalog_brands = set(
            PlatformCatalogItem.objects.filter(item_type="device_brand", is_active=True)
            .values_list("name", flat=True)
        )
        catalog_device_types = set(
            PlatformCatalogItem.objects.filter(item_type="device_type", is_active=True)
            .values_list("name", flat=True)
        )
        catalog_model_rows = list(
            PlatformCatalogItem.objects.filter(item_type="device_model", is_active=True)
            .values_list("parent_name", "name", "category")
        )
        valid_catalog_model_rows = [
            (parent_name, model_name, match_active_device_type(category, catalog_device_types))
            for parent_name, model_name, category in catalog_model_rows
            if match_active_device_type(category, catalog_device_types)
        ]
        catalog_models = {model_name for _parent, model_name, _device_type in valid_catalog_model_rows}
        catalog_model_pairs = {(parent_name, model_name) for parent_name, model_name, _device_type in valid_catalog_model_rows}
        catalog_model_type_map = {
            (parent_name.casefold(), normalize_catalog_model_name(model_name, parent_name).casefold()): device_type
            for parent_name, model_name, device_type in valid_catalog_model_rows
            if parent_name and model_name
        }
        catalog_issues = set(
            PlatformCatalogItem.objects.filter(item_type="customer_issue", is_active=True)
            .values_list("name", flat=True)
        )
    canonical_repair_type = match_active_device_type(repair_type, catalog_device_types)
    if not repair_type:
        errors["repair_type"] = "نوع دستگاه را انتخاب کنید."
    elif not canonical_repair_type:
        errors["repair_type"] = "این نوع دستگاه در داده‌های پایه سامانه فعال نیست؛ فقط گزینه‌های فعال سوپرادمین قابل پذیرش هستند."

    if detection_payload:
        expected_brand = detection_payload["brand"]
        expected_model = detection_payload["marketing_name"] or detection_payload["technical_model"]
        if normalize_catalog_model_name(device_model, device_brand).casefold() != normalize_catalog_model_name(expected_model, expected_brand).casefold():
            errors["device_model"] = "نتیجه شناسایی IMEI تغییر کرده است؛ IMEI را دوباره استعلام کنید."
        elif device_brand.casefold() != expected_brand.casefold():
            errors["device_model"] = "برند شناسایی‌شده IMEI تغییر کرده است؛ استعلام را دوباره انجام دهید."
    else:
        if imei_source in {"external", "api", "cache_l1", "cache_l2", "local_db"}:
            errors["device_model"] = "اعتبار نتیجه شناسایی پایان یافته یا نامعتبر است؛ IMEI را دوباره استعلام کنید."
        elif not device_brand or not device_model:
            errors["device_model"] = "برند والد و مدل دستگاه را کامل انتخاب کنید."
        elif device_brand.casefold() not in {value.casefold() for value in catalog_brands}:
            errors["device_model"] = "برند باید از لیست برندهای والد مخزن واحد انتخاب شود."
        else:
            catalog_models_for_brand = {
                model_name
                for parent_name, model_name, _device_type in valid_catalog_model_rows
                if parent_name.casefold() == device_brand.casefold()
            }
            selected_model_key = normalize_catalog_model_name(device_model, device_brand).casefold()
            catalog_model_keys = {
                normalize_catalog_model_name(value, device_brand).casefold()
                for value in catalog_models_for_brand
                if value
            }
            if catalog_model_keys and selected_model_key in catalog_model_keys:
                model_type = catalog_model_type_map.get((device_brand.casefold(), selected_model_key), "")
                if model_type and canonical_repair_type and device_type_key(model_type) != device_type_key(canonical_repair_type):
                    errors["device_model"] = f"این مدل برای نوع دستگاه «{model_type}» تعریف شده است؛ نوع دستگاه را مطابق مدل انتخاب کنید."
            elif not manual_model:
                errors["device_model"] = "مدل در مخزن پیدا نشد؛ گزینه ورود دستی مدل را فعال و نام دقیق مدل را ثبت کنید."
            elif len(device_model) < 2:
                errors["device_model"] = "نام مدل دستی را کامل وارد کنید."

    # A signed detection token is accepted only for an already-approved active
    # catalog model. IMEI lookup never promotes a new model from reception.
    if not detection_payload and device_brand.casefold() not in {value.casefold() for value in catalog_brands}:
        errors["device_model"] = "برند دستگاه باید از فهرست فعال مخزن مرکز کنترل انتخاب شود."

    if not re.fullmatch(r"09\d{9}", phone or ""):
        errors["phone"] = "شماره موبایل باید با 09 شروع شود و 11 رقم باشد."
    if len(name) < 3:
        errors["customer_name"] = "نام مشتری را کامل وارد کنید."
    elif not is_persian_person_name(name):
        errors["customer_name"] = "نام و نام خانوادگی مشتری باید فقط فارسی باشد."
    submitted_issues = split_issue_titles(issue)
    normalized_catalog_issues = {compact_search_value(item) for item in catalog_issues}
    if not submitted_issues:
        errors["reported_issue"] = "حداقل یک عیب را از مخزن عیوب انتخاب کنید."
    elif any(compact_search_value(item) not in normalized_catalog_issues for item in submitted_issues):
        errors["reported_issue"] = "عیب دستگاه باید فقط از فهرست عیوب مخزن مرکز کنترل انتخاب شود."
    if estimate <= 0:
        errors["estimate"] = "هزینه تقریبی الزامی است."
    if not receipt_operator:
        errors["receipt_operator"] = "ثبت‌کننده قبض الزامی است."
    if not accepted_at:
        errors["accepted_at"] = "تاریخ پذیرش الزامی است."
    if serial_mode:
        if not valid_serial_number(serial_number):
            errors["serial_number"] = "شماره سریال (SN) لپ‌تاپ/گجت را با حداقل ۳ کاراکتر لاتین یا عدد وارد کنید."
        else:
            active_repair = (
                Repair.objects.filter(device__serial_number__iexact=serial_number)
                .exclude(status__in=["delivered", "returned"])
                .order_by("-created_at")
                .first()
            )
            if active_repair:
                errors["serial_number"] = f"این SN هنوز در قبض فعال {active_repair.code} قرار دارد."
    else:
        if not imei_validation.ok:
            errors["imei"] = imei_validation.message
        if imei == IMEI_OFF_VALUE:
            brand = (post_data.get("device_brand") or "").strip()
            model = (post_data.get("device_model") or "").strip()
            if not brand or not model:
                errors["imei"] = "برای دستگاه بدون IMEI، برند والد و مدل همان برند را از مخزن واحد انتخاب کنید."
            elif manual_model or (brand, model) not in catalog_model_pairs:
                errors["device_model"] = "برای دستگاه بدون IMEI، مدل باید از فهرست مدل‌های همان برند در مخزن مرکز کنترل انتخاب شود."
        if imei_validation.ok and imei_validation.mode == "online":
            active_repair = (
                Repair.objects.filter(device__imei=imei)
                .exclude(status="delivered")
                .order_by("-created_at")
                .first()
            )
            if active_repair:
                errors["imei"] = f"این IMEI هنوز از سیستم خارج نشده است. قبض فعال: {active_repair.code}"
            theft_report = ImeiReport.objects.filter(
                imei=imei, report_type=ImeiReport.THEFT, is_active=True
            ).filter(Q(valid_until__isnull=True) | Q(valid_until__gt=timezone.now())).order_by("-created_at").first()
            if theft_report and post_data.get("theft_acknowledged") != "on":
                errors["imei"] = "برای این IMEI گزارش سرقت فعال است. هشدار را باز کنید و فقط پس از احراز مالکیت، گزینه تأیید مسئول پذیرش را فعال کنید."

    if is_colleague:
        colleague_name = (post_data.get("colleague_name") or "").strip()
        shop_name = (post_data.get("shop_name") or "").strip()
        colleague_phone = normalize_phone(post_data.get("colleague_phone"))
        if len(colleague_name) < 3:
            errors["colleague_name"] = "نام و نام خانوادگی همکار الزامی است."
        elif not is_persian_person_name(colleague_name):
            errors["colleague_name"] = "نام و نام خانوادگی همکار باید فقط فارسی باشد."
        if len(shop_name) < 2:
            errors["shop_name"] = "اسم مغازه الزامی است."
        elif not is_persian_business_name(shop_name):
            errors["shop_name"] = "نام مغازه فقط می‌تواند شامل حروف فارسی یا انگلیسی، عدد و علائم معمول باشد."
        if not re.fullmatch(r"09\d{9}", colleague_phone or ""):
            errors["colleague_phone"] = "شماره موبایل همکار معتبر نیست."

    extra_records, extra_payload_error = parse_extra_device_records(
        post_data, device_brand, device_model, issue, "", canonical_repair_type or repair_type
    )
    if extra_payload_error:
        errors["extra_devices_text"] = extra_payload_error
    primary_identifier = serial_number if serial_mode else (imei if imei and imei != IMEI_OFF_VALUE else "")
    seen_extra_identifiers = ({primary_identifier.casefold()} if serial_mode else {primary_identifier}) if primary_identifier else set()
    for line_no, parsed in enumerate(extra_records, start=1):
        extra_imei = parsed["imei"]
        extra_device_type = match_active_device_type(parsed.get("device_type"), catalog_device_types)
        if not extra_device_type:
            errors["extra_devices_text"] = f"نوع دستگاه اضافه در خط {line_no} در داده‌های پایه فعال نیست."
            break
        parsed["device_type"] = extra_device_type
        extra_serial_mode = device_uses_serial_number(extra_device_type)
        extra_detection = None
        if extra_serial_mode:
            extra_serial = normalize_serial_number(parsed.get("serial_number"))
            if extra_serial.casefold() in seen_extra_identifiers:
                errors["extra_devices_text"] = f"SN دستگاه اضافه در خط {line_no} در همین فرم تکراری است."
                break
            seen_extra_identifiers.add(extra_serial.casefold())
            if not valid_serial_number(extra_serial):
                errors["extra_devices_text"] = f"SN دستگاه اضافه در خط {line_no} معتبر نیست."
                break
            active = Repair.objects.filter(device__serial_number__iexact=extra_serial).exclude(status__in=["delivered", "returned"]).order_by("-created_at").first()
            if active:
                errors["extra_devices_text"] = f"SN دستگاه اضافه در خط {line_no} قبض فعال دارد: {active.code}"
                break
        else:
            extra_validation = validate_imei(extra_imei)
            if not extra_validation.ok:
                errors["extra_devices_text"] = f"IMEI دستگاه اضافه در خط {line_no}: {extra_validation.message}"
                break
            if extra_imei != IMEI_OFF_VALUE:
                if extra_imei in seen_extra_identifiers:
                    errors["extra_devices_text"] = f"IMEI دستگاه اضافه در خط {line_no} در همین فرم تکراری است."
                    break
                seen_extra_identifiers.add(extra_imei)
                extra_detection = load_imei_detection_token(parsed.get("detection_token"), expected_imei=extra_imei)
                if not extra_detection:
                    errors["extra_devices_text"] = f"IMEI دستگاه اضافه در خط {line_no} باید ابتدا از API یا مخزن TAC سامانه شناسایی شود؛ ورود دستی فقط با ۱۵ صفر مجاز است."
                    break
                expected_brand = (extra_detection.get("brand") or "").strip()
                expected_model = (extra_detection.get("marketing_name") or extra_detection.get("technical_model") or "").strip()
                if parsed["brand"].casefold() != expected_brand.casefold() or normalize_catalog_model_name(parsed["model"], parsed["brand"]).casefold() != normalize_catalog_model_name(expected_model, expected_brand).casefold():
                    errors["extra_devices_text"] = f"نتیجه شناسایی IMEI دستگاه اضافه در خط {line_no} تغییر کرده است؛ دوباره استعلام بگیرید."
                    break
            if extra_imei != IMEI_OFF_VALUE and Repair.objects.filter(device__imei=extra_imei).exclude(status__in=["delivered", "returned"]).exists():
                active = Repair.objects.filter(device__imei=extra_imei).exclude(status__in=["delivered", "returned"]).order_by("-created_at").first()
                errors["extra_devices_text"] = f"IMEI دستگاه اضافه در خط {line_no} قبض فعال دارد: {active.code}"
                break
            if extra_imei != IMEI_OFF_VALUE and ImeiReport.objects.filter(imei=extra_imei, report_type=ImeiReport.THEFT, is_active=True).filter(Q(valid_until__isnull=True) | Q(valid_until__gt=timezone.now())).exists():
                errors["extra_devices_text"] = f"IMEI دستگاه اضافه در خط {line_no} گزارش سرقت فعال دارد و باید جداگانه با احراز هویت پذیرش شود."
                break
        if parsed["model"] and contains_persian_letters(parsed["model"]):
            errors["extra_devices_text"] = f"مدل دستگاه اضافه در خط {line_no} باید لاتین باشد."
            break
        if parsed["brand"] not in catalog_brands:
            errors["extra_devices_text"] = f"برند دستگاه اضافه در خط {line_no} باید از مخزن مرکز کنترل انتخاب شود."
            break
        extra_model_key = (parsed["brand"].casefold(), normalize_catalog_model_name(parsed["model"], parsed["brand"]).casefold())
        extra_model_type = catalog_model_type_map.get(extra_model_key, "")
        if extra_model_type and device_type_key(extra_model_type) != device_type_key(extra_device_type):
            errors["extra_devices_text"] = f"مدل دستگاه اضافه در خط {line_no} برای نوع «{extra_model_type}» تعریف شده است."
            break
        if (extra_serial_mode or extra_imei == IMEI_OFF_VALUE) and (parsed["brand"], parsed["model"]) not in catalog_model_pairs and parsed.get("source") != "manual":
            errors["extra_devices_text"] = f"مدل دستگاه اضافه بدون IMEI در خط {line_no} باید از مدل‌های همان برند انتخاب شود."
            break
        if (extra_serial_mode or extra_imei == IMEI_OFF_VALUE) and parsed.get("source") == "manual" and len(parsed["model"].strip()) < 2:
            errors["extra_devices_text"] = f"نام مدل دستی دستگاه اضافه در خط {line_no} کامل نیست."
            break
        if any(compact_search_value(item) not in normalized_catalog_issues for item in split_issue_titles(parsed["issue"])):
            errors["extra_devices_text"] = f"عیب دستگاه اضافه در خط {line_no} باید از مخزن عیوب مرکز کنترل انتخاب شود."
            break
        if normalize_money(parsed.get("estimate")) <= 0:
            errors["extra_devices_text"] = f"مبلغ تقریبی تعمیر دستگاه شماره {line_no + 1} را وارد کنید."
            break
        if catalog_models and parsed["source"] not in {"external", "catalog", "bundled_tac", "manual"} and parsed["model"] not in catalog_models:
            errors["extra_devices_text"] = f"مدل دستگاه اضافه در خط {line_no} باید از لیست مدل‌های مخزن مرکز کنترل انتخاب شود."
            break

    return errors

def parse_extra_device_line(raw_line, default_brand="", default_model="", default_issue="", default_accessories="", default_device_type=""):
    raw_line = raw_line or ""
    if "|" in raw_line:
        parts = [part.strip() for part in raw_line.split("|")]
        if not parts:
            return None
        extra_imei = only_digits(parts[0])
        extra_brand = parts[1] if len(parts) > 1 else default_brand
        extra_model = parts[2] if len(parts) > 2 else default_model
        extra_issue = parts[3] if len(parts) > 3 else default_issue
        extra_accessories = parts[4] if len(parts) > 4 else default_accessories
        extra_source = parts[5] if len(parts) > 5 else ""
        extra_detection_token = parts[6] if len(parts) > 6 else ""
        extra_device_type = parts[7] if len(parts) > 7 else default_device_type
        extra_appearance = parts[8] if len(parts) > 8 else "خاموش"
        extra_serial = normalize_serial_number(parts[9]) if len(parts) > 9 else ""
        if not extra_imei and not device_uses_serial_number(extra_device_type):
            extra_imei = IMEI_OFF_VALUE
    else:
        parts = [part.strip() for part in re.split(r"\s*[،,]\s*", raw_line) if part.strip()]
        if not parts:
            return None
        first_digits = only_digits(parts[0])
        has_imei = bool(first_digits and len(first_digits) >= 8)
        if has_imei:
            extra_imei = first_digits
            extra_brand = parts[1] if len(parts) > 1 else default_brand
            extra_model = parts[2] if len(parts) > 2 else default_model
            extra_issue = parts[3] if len(parts) > 3 else default_issue
            extra_accessories = parts[4] if len(parts) > 4 else default_accessories
            extra_source = parts[5] if len(parts) > 5 else ""
            extra_detection_token = parts[6] if len(parts) > 6 else ""
            extra_device_type = parts[7] if len(parts) > 7 else default_device_type
            extra_appearance = parts[8] if len(parts) > 8 else "خاموش"
            extra_serial = ""
        else:
            extra_imei = IMEI_OFF_VALUE
            extra_brand = parts[0] if len(parts) > 0 else default_brand
            extra_model = parts[1] if len(parts) > 1 else default_model
            extra_issue = parts[2] if len(parts) > 2 else default_issue
            extra_accessories = parts[3] if len(parts) > 3 else default_accessories
            extra_source = parts[4] if len(parts) > 4 else ""
            extra_detection_token = parts[5] if len(parts) > 5 else ""
            extra_device_type = parts[6] if len(parts) > 6 else default_device_type
            extra_appearance = parts[7] if len(parts) > 7 else "خاموش"
            extra_serial = normalize_serial_number(parts[8]) if len(parts) > 8 else ""
    return {
        "imei": extra_imei or ("" if device_uses_serial_number(extra_device_type) else IMEI_OFF_VALUE),
        "serial_number": extra_serial,
        "brand": extra_brand or default_brand,
        "model": extra_model or default_model,
        "issue": extra_issue or default_issue,
        "accessories": extra_accessories or default_accessories,
        "source": extra_source,
        "detection_token": extra_detection_token,
        "device_type": extra_device_type or default_device_type,
        "appearance": extra_appearance or "خاموش",
    }


def parse_extra_device_records(post_data, default_brand="", default_model="", default_issue="", default_accessories="", default_device_type=""):
    """Read structured repeated-device data; keep the old line format compatible."""
    raw_payload = (post_data.get("extra_devices_payload") or "").strip()
    if raw_payload:
        try:
            payload = json.loads(raw_payload)
        except (TypeError, ValueError):
            return [], "اطلاعات دستگاه‌های اضافه قابل خواندن نیست؛ صفحه را تازه کنید و دوباره تلاش کنید."
        if not isinstance(payload, list) or len(payload) > 100:
            return [], "تعداد یا ساختار دستگاه‌های اضافه معتبر نیست."
        rows = []
        for index, raw in enumerate(payload, start=1):
            if not isinstance(raw, dict):
                return [], f"اطلاعات دستگاه شماره {index + 1} معتبر نیست."
            def text_value(key, default="", limit=3000):
                value = raw.get(key, default)
                if isinstance(value, (list, tuple)):
                    value = "، ".join(str(item).strip() for item in value if str(item).strip())
                return str(value if value is not None else default).strip()[:limit]
            device_type = text_value("device_type", default_device_type, 100)
            imei = only_digits(text_value("imei", "", 24))
            if not imei and not device_uses_serial_number(device_type):
                imei = IMEI_OFF_VALUE
            rows.append({
                "imei": imei,
                "serial_number": normalize_serial_number(text_value("serial_number", "", 120)),
                "brand": text_value("brand", default_brand, 100),
                "model": text_value("model", default_model, 160),
                "issue": text_value("issue", default_issue, 2000),
                "accessories": text_value("accessories", default_accessories, 2000),
                "source": text_value("source", "", 40),
                "detection_token": text_value("detection_token", "", 5000),
                "device_type": device_type,
                "appearance": text_value("appearance", "خاموش", 40),
                "password_type": text_value("password_type", "", 30),
                "password": text_value("password", "", 500),
                "estimate": text_value("estimate", "", 30),
                "deposit": text_value("deposit", "", 30),
                "deposit_method": text_value("deposit_method", "cash", 20),
                "deposit_cash_box": text_value("deposit_cash_box", "", 24),
                "deposit_card_reader": text_value("deposit_card_reader", "", 24),
                "deposit_bank": text_value("deposit_bank", "", 24),
            })
        return rows, ""

    legacy_text = (post_data.get("extra_devices_text") or "").strip()
    rows = []
    for raw_line in legacy_text.splitlines():
        parsed = parse_extra_device_line(raw_line, default_brand, default_model, default_issue, default_accessories, default_device_type)
        if parsed:
            rows.append(parsed)
    return rows, ""


def outsource_target_job_for_repair(repair):
    """Return the shared outsource job only for its owning target tenant."""
    organization_id = getattr(repair, "organization_id", None)
    if not organization_id or not getattr(repair, "pk", None):
        return None
    from saas.models import WorkshopOutsourceJob
    from saas.services import public_schema_context

    with public_schema_context():
        return (
            WorkshopOutsourceJob.objects.select_related("source_organization")
            .filter(target_organization_id=organization_id, target_repair_id=repair.pk)
            .exclude(status="cancelled")
            .first()
        )

__all__ = ['sync_outsource_target_result', 'outsource_target_job_for_repair', 'device_type_key', 'notify_ready_for_delivery', 'default_warranty_plan', 'repair_covered_items_text', 'issue_warranty_for_repair', 'explicitly_issue_warranty', 'explicitly_issue_default_warranty', 'sms_context_for_repair', 'queue_sms_from_template', 'queue_generic_status_sms', 'delivery_account_summary_values', 'queue_delivery_account_summary', 'queue_delivery_completion_sms', 'queue_account_settled_sms', 'send_or_mark_sms', 'jalali_today_offset', 'pickup_time_slots', 'issue_price_lookup', 'repair_estimate_suggestion', 'validate_repair_payload', 'parse_extra_device_line', 'parse_extra_device_records', 'device_uses_serial_number', 'normalize_serial_number', 'valid_serial_number']


def ready_for_delivery_sms_template_code(repair, *, include_price=False):
    """Select the customer/colleague variant for the repair outcome event."""
    is_colleague = bool(repair.device.customer.is_colleague)
    if repair.repair_result == "success":
        if include_price:
            return "repair_success_colleague_with_amount" if is_colleague else "repair_success_customer_with_amount"
        return "repair_success_colleague_without_amount" if is_colleague else "repair_success_customer_without_amount"
    # No-action is its own customer-facing event; do not replace it with the
    # generic amount-bearing status template when the operator enabled prices.
    if repair.repair_result == "no_action":
        return "repair_no_action_ready"
    if include_price:
        return "repair_status_changed_with_amount"
    return {
        "failed": "repair_failed_ready",
    }.get(repair.repair_result, "repair_ready_without_amount")
