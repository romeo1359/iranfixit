from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import RepairNotification, SmsProviderSetting
from .sms_service import (
    charge_organization_sms_wallet_with_balance,
    get_maxsms_outbox_status,
    maxsms_report_cost_toman,
    refund_organization_sms_wallet,
    sms_wallet_charge_toman,
)


FINAL_FAILED_STATES = {"3", "4", "7", "8", "9"}
PENDING_STATES = {"0", "1", "2", "5"}
SENT_STATES = {"6"}
MIN_PROVIDER_CHECK_DELAY = timedelta(seconds=30)


def _append_note(current, value):
    values = [str(current or "").strip(), str(value or "").strip()]
    return " | ".join(item for item in values if item)[:300]


def charge_accepted_notification(notification):
    """Debit once after the provider accepted a real SMS submission.

    Delivery status remains independently reconciled; a provider acceptance
    is the billing event because the provider may charge before handset receipt.
    """
    with transaction.atomic():
        locked = RepairNotification.all_objects.select_for_update().get(pk=notification.pk)
        if locked.wallet_charged_at:
            return locked.wallet_charged_toman
        if locked.delivery_status not in {"submitted", "sent"}:
            return Decimal("0")
        amount = sms_wallet_charge_toman(SmsProviderSetting.current(), locked.message)
        if amount <= 0:
            return Decimal("0")
        locked = (
            RepairNotification.all_objects.select_related("repair", "repair__organization", "organization")
            .get(pk=locked.pk)
        )
        organization = locked.organization or getattr(locked.repair, "organization", None)
        balance_before, deducted, balance_after = charge_organization_sms_wallet_with_balance(organization, amount)
        locked.wallet_charged_toman = deducted
        locked.wallet_charged_at = timezone.now()
        locked.wallet_balance_before_toman = balance_before
        locked.wallet_balance_after_toman = balance_after
        if deducted < amount:
            note = f"ارسال توسط سرویس پذیرفته شد؛ از هزینهٔ {amount:.0f} تومان، به‌علت کمبود اعتبار {deducted:.0f} تومان کسر شد."
        else:
            note = f"هزینهٔ {amount:.0f} تومان پس از پذیرش ارسال توسط سرویس کسر شد."
        locked.manual_note = _append_note(locked.manual_note, note)
        locked.save(update_fields=["wallet_charged_toman", "wallet_charged_at", "wallet_balance_before_toman", "wallet_balance_after_toman", "manual_note"])
        notification.wallet_charged_toman = locked.wallet_charged_toman
        notification.wallet_charged_at = locked.wallet_charged_at
        notification.wallet_balance_before_toman = locked.wallet_balance_before_toman
        notification.wallet_balance_after_toman = locked.wallet_balance_after_toman
        notification.manual_note = locked.manual_note
        return deducted


def _charge_confirmed_notification(notification, report=None):
    """Keep the already-reserved wallet amount; enrich it with final delivery cost."""
    with transaction.atomic():
        # Lock only the notification row. PostgreSQL rejects FOR UPDATE on
        # nullable outer-join sides produced by select_related(). Related rows
        # are loaded afterwards without locking.
        locked = RepairNotification.all_objects.select_for_update().get(pk=notification.pk)
        locked = (
            RepairNotification.all_objects.select_related("repair", "repair__organization", "organization")
            .get(pk=locked.pk)
        )
        if locked.wallet_charged_at:
            # Preserve the amount charged to the tenant at the configured
            # tariff, while recording provider-reported cost separately.
            actual_cost = maxsms_report_cost_toman(report.raw or {}) if report is not None else Decimal("0")
            if actual_cost > 0 and actual_cost != Decimal(locked.provider_cost_toman or 0):
                locked.provider_cost_toman = actual_cost
                locked.provider_status_checked_at = timezone.now()
                locked.save(update_fields=["provider_cost_toman", "provider_status_checked_at"])
                notification.provider_cost_toman = locked.provider_cost_toman
                notification.provider_status_checked_at = locked.provider_status_checked_at
            return locked.wallet_charged_toman
        # Legacy notifications may predate charge-on-accept. Charge those by
        # the same configured tenant tariff; provider cost is reporting-only.
        amount = sms_wallet_charge_toman(SmsProviderSetting.current(), locked.message)
        organization = locked.organization or getattr(locked.repair, "organization", None)
        if amount <= 0:
            locked.provider_status_checked_at = timezone.now()
            locked.manual_note = _append_note(
                locked.manual_note,
                "ارسال تأیید شد؛ مبلغ کسرشده سرویس‌دهنده در گزارش قابل تشخیص نبود.",
            )
            locked.save(update_fields=["provider_status_checked_at", "manual_note"])
            return Decimal("0")
        actual_cost = maxsms_report_cost_toman(report.raw or {}) if report is not None else Decimal("0")
        balance_before, deducted, balance_after = charge_organization_sms_wallet_with_balance(organization, amount)
        if actual_cost > 0:
            locked.provider_cost_toman = actual_cost
        locked.wallet_charged_toman = deducted
        locked.wallet_charged_at = timezone.now()
        locked.wallet_balance_before_toman = balance_before
        locked.wallet_balance_after_toman = balance_after
        locked.provider_status_checked_at = timezone.now()
        if deducted < amount:
            locked.manual_note = _append_note(
                locked.manual_note,
                f"هزینه واقعی {amount:.0f} تومان بود؛ به علت کمبود شارژ {deducted:.0f} تومان کسر شد.",
            )
        else:
            locked.manual_note = _append_note(
                locked.manual_note,
                f"هزینه واقعی پیامک {amount:.0f} تومان از شارژ پنل کسر شد.",
            )
        update_fields = ["wallet_charged_toman", "wallet_charged_at", "wallet_balance_before_toman", "wallet_balance_after_toman", "provider_status_checked_at", "manual_note"]
        if actual_cost > 0:
            update_fields.append("provider_cost_toman")
        locked.save(update_fields=update_fields)
        notification.provider_cost_toman = locked.provider_cost_toman
        notification.wallet_charged_toman = locked.wallet_charged_toman
        notification.wallet_charged_at = locked.wallet_charged_at
        notification.wallet_balance_before_toman = locked.wallet_balance_before_toman
        notification.wallet_balance_after_toman = locked.wallet_balance_after_toman
        notification.provider_status_checked_at = locked.provider_status_checked_at
        notification.manual_note = locked.manual_note
        return deducted


def _refund_failed_notification(notification):
    """Refund the reservation once after a provider reports a terminal failure."""
    with transaction.atomic():
        locked = RepairNotification.all_objects.select_for_update().get(pk=notification.pk)
        if locked.delivery_status != "failed" or locked.wallet_refunded_at:
            return Decimal("0")
        charged = Decimal(locked.wallet_charged_toman or 0)
        if charged <= 0:
            return Decimal("0")
        related = RepairNotification.all_objects.select_related(
            "repair", "repair__organization", "organization"
        ).get(pk=locked.pk)
        organization = related.organization or getattr(related.repair, "organization", None)
        refunded = refund_organization_sms_wallet(organization, charged)
        if refunded <= 0:
            return Decimal("0")
        locked.wallet_refunded_toman = refunded
        locked.wallet_refunded_at = timezone.now()
        locked.manual_note = _append_note(
            locked.manual_note,
            f"سرویس پیامک ارسال را ناموفق اعلام کرد؛ {refunded:.0f} تومان به اعتبار پنل برگشت داده شد.",
        )
        locked.save(update_fields=["wallet_refunded_toman", "wallet_refunded_at", "manual_note"])
        notification.wallet_refunded_toman = locked.wallet_refunded_toman
        notification.wallet_refunded_at = locked.wallet_refunded_at
        notification.manual_note = locked.manual_note
        return refunded


def _mark_sent(notification, *, note="", provider_message_id="", report=None):
    notification.delivery_status = "sent"
    notification.is_sent = True
    notification.sent_at = notification.sent_at or timezone.now()
    notification.failed_at = None
    notification.error_message = ""
    notification.provider_status_checked_at = timezone.now()
    if provider_message_id:
        notification.provider_message_id = provider_message_id[:120]
    if note:
        notification.manual_note = _append_note(notification.manual_note, note)
    notification.save(update_fields=[
        "delivery_status", "is_sent", "sent_at", "failed_at", "error_message",
        "provider_message_id", "manual_note", "provider_status_checked_at",
    ])
    _charge_confirmed_notification(notification, report=report)
    return "sent"


def reconcile_notification(notification, provider=None, *, force=False):
    """Check provider state after 30 seconds and debit the tenant exactly once."""
    provider = provider or SmsProviderSetting.current()
    if notification.channel != "sms":
        return notification.delivery_status
    submitted_at = notification.sent_at or notification.created_at
    if not force and submitted_at and timezone.now() < submitted_at + MIN_PROVIDER_CHECK_DELAY:
        return notification.delivery_status

    if notification.provider_message_id and provider.provider == "maxsms":
        report = get_maxsms_outbox_status(provider, notification.provider_message_id)
        notification.provider_status_checked_at = timezone.now()
        if report.success:
            state_id = str((report.raw or {}).get("state_id") or "")
            provider_label = str((report.raw or {}).get("status") or "").strip()
            if state_id in SENT_STATES:
                return _mark_sent(
                    notification,
                    note=f"تأیید سرویس‌دهنده: {provider_label or 'ارسال موفق'}",
                    report=report,
                )
            if state_id in PENDING_STATES:
                notification.delivery_status = "submitted"
                notification.is_sent = False
                notification.failed_at = None
                notification.error_message = ""
                notification.manual_note = _append_note(
                    notification.manual_note,
                    f"وضعیت سرویس‌دهنده: {provider_label or 'در حال پردازش'}",
                )
                notification.save(update_fields=[
                    "delivery_status", "is_sent", "failed_at", "error_message",
                    "manual_note", "provider_status_checked_at",
                ])
                return "submitted"
            if state_id in FINAL_FAILED_STATES:
                notification.delivery_status = "failed"
                notification.is_sent = False
                notification.failed_at = notification.failed_at or timezone.now()
                notification.error_message = f"گزارش سرویس‌دهنده: {provider_label or 'ارسال ناموفق'}"[:300]
                notification.save(update_fields=[
                    "delivery_status", "is_sent", "failed_at", "error_message",
                    "provider_status_checked_at",
                ])
                _refund_failed_notification(notification)
                return "failed"
        else:
            notification.manual_note = _append_note(
                notification.manual_note,
                f"بررسی وضعیت ناموفق بود: {report.error}",
            )
            notification.save(update_fields=["manual_note", "provider_status_checked_at"])

    if notification.delivery_status == "failed":
        start = notification.created_at - timedelta(minutes=15)
        end = notification.created_at + timedelta(minutes=15)
        twin = (
            RepairNotification.all_objects
            .filter(
                channel="sms",
                repair_id=notification.repair_id,
                recipient=notification.recipient,
                message=notification.message,
                delivery_status__in=["sent", "manual_done"],
                created_at__range=(start, end),
            )
            .exclude(pk=notification.pk)
            .order_by("-sent_at", "-created_at")
            .first()
        )
        if twin:
            notification.provider_cost_toman = twin.provider_cost_toman
            notification.save(update_fields=["provider_cost_toman"])
            return _mark_sent(
                notification,
                note=f"تطبیق خودکار با ارسال موفق ردیف {twin.pk}",
                provider_message_id=twin.provider_message_id,
            )
    if notification.delivery_status == "sent" and not notification.wallet_charged_at:
        _charge_confirmed_notification(notification)
    return notification.delivery_status
