from __future__ import annotations
from .sms_templates import sms_event_is_enabled_for_recipient


from datetime import timedelta
from decimal import Decimal
from statistics import median

from django.utils import timezone

from billing.models import FinancialTransaction, Invoice
from customers.models import Customer

from .models import RepairFinancialSetting, RepairNotification, SmsProviderSetting, SmsScenarioPreference, SmsTemplate, WorkshopProfile
from .sms_service import send_sms
from .sms_templates import ensure_default_sms_templates, render_sms_body, sms_pattern_variable_order
from .views import format_jalali_date, invoice_amounts, money_display, queue_sms_from_template


def _customer_debt(customer: Customer):
    rows = []
    total = Decimal("0")
    invoices = (
        Invoice.objects.filter(repair__device__customer=customer, is_paid=False)
        .select_related("repair", "repair__device", "repair__device__customer")
        .order_by("-id")
    )
    for invoice in invoices:
        amount = invoice_amounts(invoice, invoice.repair)["payable"]
        if amount > 0:
            rows.append((invoice, amount))
            total += amount
    return total, rows


def _payment_interval_days(customer: Customer) -> int | None:
    dates = list(
        FinancialTransaction.objects.filter(
            kind="receipt",
            invoice__repair__device__customer=customer,
        )
        .order_by("-created_at")
        .values_list("created_at", flat=True)[:5]
    )
    if len(dates) < 2:
        return None
    gaps = [max(1, (dates[index] - dates[index + 1]).days) for index in range(len(dates) - 1)]
    return max(3, min(30, int(round(median(gaps)))))


def smart_reminder_interval(customer: Customer, debt: Decimal) -> int:
    configured = int(getattr(customer, "debt_reminder_interval_days", 0) or 0)
    if configured:
        base = configured
    elif customer.status == "blocked":
        base = 3
    elif customer.status == "vip" or customer.is_colleague:
        base = 14
    else:
        base = 7

    payment_interval = _payment_interval_days(customer)
    if payment_interval:
        # Customer behavior matters, but never lets reminders become abusive.
        base = int(round((base + payment_interval) / 2))

    credit_limit = Decimal(customer.credit_limit or 0)
    if credit_limit > 0 and debt <= credit_limit:
        base += 3
    elif debt > max(credit_limit, Decimal("0")) and debt >= Decimal("5000000"):
        base -= 2

    return max(2, min(30, base))


def schedule_customer_debt_reminder(customer: Customer, *, now=None):
    now = now or timezone.now()
    if customer.status == "inactive" or not customer.phone or not getattr(customer, "debt_reminder_enabled", True):
        return None

    debt, invoice_rows = _customer_debt(customer)
    if debt <= 0 or not invoice_rows:
        return None

    # The workshop-level switch promises a weekly cadence. Per-person settings
    # may make it less frequent, but never more frequent than once a week.
    interval_days = max(7, smart_reminder_interval(customer, debt))
    latest_payment = (
        FinancialTransaction.objects.filter(
            kind="receipt", invoice__repair__device__customer=customer
        )
        .order_by("-created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    latest_reminder = (
        RepairNotification.objects.filter(
            kind="debt_reminder",
            channel="sms",
            repair__device__customer=customer,
        )
        .order_by("-created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    latest_invoice_at = max((row[0].repair.created_at for row in invoice_rows), default=None)
    anchors = [value for value in (latest_payment, latest_reminder, latest_invoice_at) if value]
    anchor = max(anchors) if anchors else now - timedelta(days=interval_days)
    if now < anchor + timedelta(days=interval_days):
        return None

    if RepairNotification.objects.filter(
        kind="debt_reminder",
        channel="sms",
        repair__device__customer=customer,
        delivery_status="queued",
    ).exists():
        return None

    # Attach the reminder to the largest open invoice so the report remains actionable.
    invoice, _amount = max(invoice_rows, key=lambda item: item[1])
    return queue_sms_from_template(
        None,
        invoice.repair,
        "debt_reminder",
        kind="debt_reminder",
        recipient=customer.phone,
        force=True,
        context_extra={"amount_due": money_display(debt)},
    )


def _party_balance(party):
    if getattr(party, "ledger_only", False) and getattr(party, "balance_is_initialized", False):
        return Decimal(party.current_balance or 0)
    debit = max(Decimal(party.opening_balance or 0), Decimal("0"))
    credit = abs(min(Decimal(party.opening_balance or 0), Decimal("0")))
    for kind, amount in FinancialTransaction.objects.filter(party=party).values_list("kind", "amount"):
        amount = Decimal(amount or 0)
        if kind in {"sale", "party_debt", "payment", "expense", "petty_out"}:
            debit += amount
        elif kind in {"receipt", "purchase"}:
            credit += amount
    return debit - credit


def schedule_party_debt_reminder(party, *, now=None):
    now = now or timezone.now()
    if not party.phone or not party.debt_reminder_enabled:
        return None
    if Customer.objects.filter(phone=party.phone).exists():
        return None
    debt = _party_balance(party)
    if debt <= 0:
        return None
    interval_days = max(7, min(90, int(party.debt_reminder_interval_days or 7)))
    if party.last_debt_reminder_at and now < party.last_debt_reminder_at + timedelta(days=interval_days):
        return None

    ensure_default_sms_templates()
    template = SmsTemplate.all_objects.filter(
        organization__isnull=True, code="debt_reminder", is_active=True
    ).first()
    if not template:
        return None
    organization = getattr(party, "organization", None)
    preference = SmsScenarioPreference.all_objects.filter(
        organization=organization, scenario_code="debt_reminder"
    ).first() if organization else None
    if preference and (not preference.is_enabled or not preference.send_automatically):
        return None
    mode = preference.send_mode if preference and preference.send_mode in {"text", "pattern"} else template.send_mode
    pattern_code = (preference.pattern_code_override if preference and preference.pattern_code_override else template.pattern_code)
    if mode == "pattern" and not pattern_code:
        mode = "text"
    workshop = WorkshopProfile.current()
    context = {
        "customer_name": party.name,
        "amount_due": money_display(debt),
        "debt_schedule": f"هر {interval_days} روز",
        "workshop_name": workshop.brand_name or workshop.name,
        "repair_code": "حساب طرف‌حساب",
        "short_link": "",
    }
    try:
        body = render_sms_body(template, context)
    except ValueError:
        return None
    ordered = sms_pattern_variable_order(template.body) if mode == "pattern" else []
    result = send_sms(
        SmsProviderSetting.current(),
        party.phone,
        body,
        refresh_balance=True,
        pattern_code=pattern_code if mode == "pattern" else "",
        pattern_params={name: str(context.get(name, "")) for name in ordered} if mode == "pattern" else None,
        organization=organization,
        charge_wallet=False,
    )
    if not result.success:
        return None
    party.last_debt_reminder_at = now
    party.save(update_fields=["last_debt_reminder_at", "updated_at"])
    return party


def send_party_settlement_thanks(party, *, now=None):
    now = now or timezone.now()
    if not party or not party.phone:
        return None
    ensure_default_sms_templates()
    template = SmsTemplate.all_objects.filter(
        organization__isnull=True, code="account_settled", is_active=True
    ).first()
    if not template:
        return None
    organization = getattr(party, "organization", None)
    if not sms_event_is_enabled_for_recipient(
        organization, "account_settled", phone=party.phone,
    ):
        return None
    preference = SmsScenarioPreference.all_objects.filter(
        organization=organization, scenario_code="account_settled"
    ).first() if organization else None
    mode = preference.send_mode if preference and preference.send_mode in {"text", "pattern"} else template.send_mode
    pattern_code = preference.pattern_code_override if preference and preference.pattern_code_override else template.pattern_code
    if mode == "pattern" and not pattern_code:
        mode = "text"
    workshop = WorkshopProfile.current()
    context = {
        "customer_name": party.name,
        "repair_code": "حساب مالی",
        "settlement_date": format_jalali_date(timezone.localtime(now)),
        "workshop_name": workshop.brand_name or workshop.name,
    }
    try:
        body = render_sms_body(template, context)
    except ValueError:
        return None
    ordered = sms_pattern_variable_order(template.body) if mode == "pattern" else []
    result = send_sms(
        SmsProviderSetting.current(), party.phone, body, refresh_balance=True,
        pattern_code=pattern_code if mode == "pattern" else "",
        pattern_params={name: str(context.get(name, "")) for name in ordered} if mode == "pattern" else None,
        organization=organization, charge_wallet=False,
    )
    return result if result.success else None


def schedule_smart_debt_reminders(*, limit=300):
    if not RepairFinancialSetting.current().weekly_debt_sms_enabled:
        return 0, 0
    created = 0
    checked = 0
    for customer in Customer.objects.exclude(status="inactive").order_by("id")[:limit]:
        checked += 1
        if schedule_customer_debt_reminder(customer):
            created += 1
    from billing.models import AccountParty
    for party in AccountParty.objects.filter(debt_reminder_enabled=True).order_by("id")[:limit]:
        checked += 1
        if schedule_party_debt_reminder(party):
            created += 1
    return checked, created
