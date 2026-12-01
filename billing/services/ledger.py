from __future__ import annotations

from django.db import IntegrityError, transaction

from billing.models import FinancialTransaction


@transaction.atomic
def post_financial_transaction(*, idempotency_key="", **values):
    """Create one immutable ledger row and its derived state atomically.

    Model-level synchronization is retained as a compatibility safety net for
    legacy call sites; new write paths should call this explicit service.
    """
    key = str(idempotency_key or "").strip()[:120]
    organization = values.get("organization")
    organization_id = values.get("organization_id") or getattr(organization, "pk", None)
    if key:
        existing = FinancialTransaction.all_objects.filter(
            organization_id=organization_id,
            idempotency_key=key,
        ).first()
        if existing:
            return existing, False
    try:
        # The inner savepoint keeps the outer atomic block usable when two
        # concurrent requests race on the unique idempotency constraint.
        with transaction.atomic():
            return FinancialTransaction.objects.create(idempotency_key=key, **values), True
    except IntegrityError:
        if not key:
            raise
        return FinancialTransaction.all_objects.get(
            organization_id=organization_id,
            idempotency_key=key,
        ), False


@transaction.atomic
def delete_financial_transactions_safely(queryset):
    """Delete ledger rows through the model lifecycle, never QuerySet.delete().

    ``FinancialTransaction.delete()`` reverses cached bank/party/petty balances
    and summary rows. Django's bulk QuerySet.delete() bypasses that model method,
    which can leave derived accounting state stale even though the source ledger
    row is gone. Locking the selected rows also serializes concurrent edits.
    """
    ids = list(queryset.values_list("pk", flat=True))
    if not ids:
        return 0
    deleted = 0
    rows = FinancialTransaction.all_objects.select_for_update().filter(pk__in=ids).order_by("pk")
    for row in rows:
        row.delete()
        deleted += 1
    return deleted
