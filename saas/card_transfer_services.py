"""Tenant-safe workflow for manually verified SaaS card transfers."""

from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import PlatformCardTransferSetting, SaasCardTransferProof, SaasPurchaseInvoice


_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def digits(value):
    return "".join(char for char in str(value or "").translate(_PERSIAN_DIGITS) if char.isdigit())


def parse_amount_toman(value):
    raw = str(value or "").translate(_PERSIAN_DIGITS).replace(",", "").replace("٬", "").strip()
    try:
        amount = Decimal(raw)
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("مبلغ واریزی را به‌درستی وارد کنید.")
    if not amount.is_finite() or amount <= 0 or amount > Decimal("999999999999.99"):
        raise ValidationError("مبلغ واریزی باید بزرگ‌تر از صفر و معتبر باشد.")
    return amount


def card_transfer_confirmation_amount(invoice):
    """Return the administrator confirmation amount after tax treatment.

    SMS top-ups collect the gross invoice amount, but only the untaxed
    subtotal is credited to the SMS wallet. Other SaaS invoices are confirmed
    against their full payable amount.
    """
    if getattr(invoice, "kind", "") == "sms_topup":
        return Decimal(invoice.subtotal_toman or 0)
    return Decimal(invoice.amount_toman or 0)


def card_transfer_amounts_match(invoice, proof, confirmed_amount):
    """Match the gross bank receipt and the post-tax approval amount."""
    gross_invoice_amount = Decimal(invoice.amount_toman or 0)
    gross_received_amount = Decimal(proof.amount_toman or 0)
    return (
        gross_received_amount == gross_invoice_amount
        and Decimal(confirmed_amount or 0) == card_transfer_confirmation_amount(invoice)
    )


def parse_transfer_datetime(value, time_value="00:00"):
    value = str(value or "").translate(_PERSIAN_DIGITS).strip()
    try:
        if "T" in value:
            parsed = datetime.fromisoformat(value)
        else:
            import jdatetime

            year, month, day = (int(part) for part in value.replace("-", "/").split("/"))
            hour, minute = (int(part) for part in str(time_value or "00:00").translate(_PERSIAN_DIGITS).split(":")[:2])
            gregorian_date = jdatetime.date(year, month, day).togregorian()
            parsed = datetime.combine(gregorian_date, time(hour=hour, minute=minute))
    except (ImportError, TypeError, ValueError):
        raise ValidationError("تاریخ و ساعت انتقال معتبر نیست.")
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    if parsed > timezone.now() + timedelta(minutes=10):
        raise ValidationError("زمان انتقال نمی‌تواند در آینده باشد.")
    return parsed


def submit_saas_card_transfer(*, invoice_id, organization_id, actor, amount_toman, transferred_at, reference_code, transferred_time="00:00"):
    """Submit a payment claim, never settle or activate the invoice."""
    amount_toman = parse_amount_toman(amount_toman)
    reference_code = str(reference_code or "").strip()[:100]
    if len(reference_code) < 4:
        raise ValidationError("شماره پیگیری انتقال را کامل وارد کنید.")
    transferred_at = parse_transfer_datetime(transferred_at, transferred_time)

    with transaction.atomic():
        setting = PlatformCardTransferSetting.current()
        if not setting.is_configured:
            raise ValidationError("پرداخت کارت به کارت توسط مدیریت پلتفرم فعال نشده است.")
        invoice = SaasPurchaseInvoice.objects.select_for_update().get(pk=invoice_id, organization_id=organization_id)
        if invoice.is_settled or invoice.status == "cancelled":
            raise ValidationError("این فاکتور دیگر قابل ثبت رسید نیست.")
        if amount_toman != invoice.amount_toman:
            raise ValidationError("برای تسویه این فاکتور، مبلغ واریزی باید دقیقاً برابر مبلغ نهایی فاکتور باشد.")
        if (
            invoice.status == "pending_payment"
            and invoice.gateway_code not in {"", "card_transfer"}
            and invoice.tracking_code
        ):
            raise ValidationError("برای این فاکتور پرداخت دیگری در حال بررسی است؛ از ثبت پرداخت تکراری خودداری کنید.")

        try:
            proof, created = SaasCardTransferProof.objects.select_for_update().get_or_create(
                invoice=invoice,
                defaults={
                    "amount_toman": amount_toman,
                    "destination_card_number": digits(setting.card_number),
                    "destination_account_holder": setting.account_holder.strip(),
                    "transferred_at": transferred_at,
                    "reference_code": reference_code,
                    "submitted_by": actor,
                },
            )
        except IntegrityError:
            raise ValidationError("این شماره پیگیری قبلاً برای فاکتور دیگری ثبت شده است.")

        if not created:
            if proof.status == SaasCardTransferProof.STATUS_SUBMITTED:
                raise ValidationError("رسید این فاکتور قبلاً ثبت شده و در انتظار بررسی است.")
            if proof.status == SaasCardTransferProof.STATUS_APPROVED:
                raise ValidationError("این رسید قبلاً تأیید شده است.")
            proof.amount_toman = amount_toman
            proof.confirmed_amount_toman = None
            proof.destination_card_number = digits(setting.card_number)
            proof.destination_account_holder = setting.account_holder.strip()
            proof.transferred_at = transferred_at
            proof.reference_code = reference_code
            proof.submitted_by = actor
            proof.status = SaasCardTransferProof.STATUS_SUBMITTED
            proof.reviewed_by = None
            proof.reviewed_at = None
            proof.review_note = ""
            try:
                proof.save()
            except IntegrityError:
                raise ValidationError("این شماره پیگیری قبلاً برای فاکتور دیگری ثبت شده است.")

        invoice.gateway_code = "card_transfer"
        invoice.tracking_code = reference_code
        invoice.status = "pending_payment"
        invoice.save(update_fields=["gateway_code", "tracking_code", "status", "updated_at"])
        return invoice, proof
