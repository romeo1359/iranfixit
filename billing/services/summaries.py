from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import F, Sum, Value
from django.db.models.functions import Coalesce

from billing.models import FinancialDailySummary, FinancialMonthlySummary, FinancialTransaction


SUMMARY_FIELDS = {
    "receipt": "receipt_total",
    "payment": "payment_total",
    "expense": "expense_total",
    "purchase": "purchase_total",
    "sale": "sale_total",
    "sale_return": "sale_return_total",
    "petty_in": "petty_in_total",
    "petty_out": "petty_out_total",
    "party_debt": "party_debt_total",
}
TOTAL_FIELDS = tuple(SUMMARY_FIELDS.values())
ZERO = Decimal("0")


def _cache_key(organization_id, date_from, date_to):
    return f"billing:summary:v1:{organization_id or 0}:{date_from}:{date_to}"


def invalidate_financial_summary_cache(organization_id):
    # Versioned keys are short-lived; deletion covers the common dashboard windows.
    today = date.today()
    candidates = [
        (today, today),
        (today - timedelta(days=6), today),
        (today - timedelta(days=29), today),
        (today.replace(day=1), today),
    ]
    try:
        cache.delete_many([_cache_key(organization_id, start, end) for start, end in candidates])
    except Exception:
        pass


def _get_locked_summary(model, lookup):
    try:
        return model.all_objects.select_for_update().get(**lookup)
    except model.DoesNotExist:
        try:
            return model.all_objects.create(**lookup)
        except IntegrityError:
            return model.all_objects.select_for_update().get(**lookup)


def _apply(model, lookup, field, amount_delta, count_delta):
    with transaction.atomic():
        row = _get_locked_summary(model, lookup)
        model.all_objects.filter(pk=row.pk).update(
            **{
                field: F(field) + Decimal(amount_delta),
                "transaction_count": F("transaction_count") + count_delta,
            }
        )


def _values(row):
    return {
        "kind": row.kind,
        "amount": Decimal(row.amount or 0),
        "transaction_date": row.transaction_date,
        "organization_id": row.organization_id,
    }


def _apply_values(values, sign=1):
    field = SUMMARY_FIELDS.get(values.get("kind"))
    tx_date = values.get("transaction_date")
    if not field or not tx_date:
        return
    organization_id = values.get("organization_id")
    amount = Decimal(values.get("amount") or 0) * sign
    _apply(
        FinancialDailySummary,
        {"organization_id": organization_id, "date": tx_date},
        field,
        amount,
        sign,
    )
    _apply(
        FinancialMonthlySummary,
        {"organization_id": organization_id, "year": tx_date.year, "month": tx_date.month},
        field,
        amount,
        sign,
    )
    invalidate_financial_summary_cache(organization_id)


def sync_transaction_summaries(transaction_row, old_values=None):
    if old_values:
        _apply_values(old_values, -1)
    _apply_values(_values(transaction_row), 1)


def reverse_transaction_summaries(transaction_row):
    _apply_values(_values(transaction_row), -1)


def _aggregate_transactions(queryset):
    grouped = {row["kind"]: Decimal(row["total"] or 0) for row in queryset.values("kind").annotate(total=Sum("amount"))}
    values = {field: grouped.get(kind, ZERO) for kind, field in SUMMARY_FIELDS.items()}
    values["transaction_count"] = queryset.filter(kind__in=SUMMARY_FIELDS).count()
    return values


def rebuild_daily_summary(target_date, *, organization_id=None, write=True):
    queryset = FinancialTransaction.all_objects.filter(
        organization_id=organization_id,
        transaction_date=target_date,
    )
    values = _aggregate_transactions(queryset)
    lookup = {"organization_id": organization_id, "date": target_date}
    existing = FinancialDailySummary.all_objects.filter(**lookup).first()
    current = {field: getattr(existing, field, ZERO) if existing else ZERO for field in (*TOTAL_FIELDS, "transaction_count")}
    if write:
        FinancialDailySummary.all_objects.update_or_create(defaults=values, **lookup)
        invalidate_financial_summary_cache(organization_id)
    return current, values


def rebuild_monthly_summary(year, month, *, organization_id=None, write=True):
    rows = FinancialDailySummary.all_objects.filter(organization_id=organization_id, date__year=year, date__month=month)
    aggregates = rows.aggregate(
        **{field: Coalesce(Sum(field), Value(ZERO)) for field in TOTAL_FIELDS},
        transaction_count=Coalesce(Sum("transaction_count"), Value(0)),
    )
    lookup = {"organization_id": organization_id, "year": year, "month": month}
    existing = FinancialMonthlySummary.all_objects.filter(**lookup).first()
    current = {field: getattr(existing, field, ZERO) if existing else ZERO for field in (*TOTAL_FIELDS, "transaction_count")}
    if write:
        FinancialMonthlySummary.all_objects.update_or_create(defaults=aggregates, **lookup)
    return current, aggregates


def rebuild_summary_range(date_from, date_to, *, organization_id=None, write=True):
    results = []
    touched_months = set()
    cursor = date_from
    while cursor <= date_to:
        current, expected = rebuild_daily_summary(cursor, organization_id=organization_id, write=write)
        results.append(("daily", cursor, current, expected))
        touched_months.add((cursor.year, cursor.month))
        cursor += timedelta(days=1)
    for year, month in sorted(touched_months):
        current, expected = rebuild_monthly_summary(year, month, organization_id=organization_id, write=write)
        results.append(("monthly", f"{year:04d}-{month:02d}", current, expected))
    return results


def period_summary(date_from, date_to, *, organization_id=None, use_cache=True):
    key = _cache_key(organization_id, date_from, date_to)
    if use_cache:
        try:
            cached = cache.get(key)
            if cached is not None:
                return cached
        except Exception:
            pass
    rows = FinancialDailySummary.objects.filter(date__gte=date_from, date__lte=date_to)
    if organization_id:
        rows = FinancialDailySummary.all_objects.filter(
            organization_id=organization_id, date__gte=date_from, date__lte=date_to
        )
    values = rows.aggregate(
        **{field: Coalesce(Sum(field), Value(ZERO)) for field in TOTAL_FIELDS},
        transaction_count=Coalesce(Sum("transaction_count"), Value(0)),
    )
    try:
        cache.set(key, values, timeout=45)
    except Exception:
        pass
    return values
