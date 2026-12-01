from __future__ import annotations

from decimal import Decimal
import re

from django.db import transaction
from django.db.models import Case, CharField, DecimalField, F, Max, Sum, Value, When
from django.db.models.functions import Coalesce, Least, Replace
from django.utils import timezone

from billing.models import AccountParty, BankAccount, CashBox, CashBoxReconciliation, FinancialTransaction, Invoice, PettyCashFund


ZERO = Decimal("0")
MONEY_FIELD = DecimalField(max_digits=20, decimal_places=2)
INCOMING_KINDS = {"receipt", "sale", "cash_deposit"}
OUTGOING_KINDS = {"payment", "expense", "purchase", "petty_in", "petty_out", "sale_return", "cash_withdrawal"}
CASHBOX_INCOMING_KINDS = {"receipt", "sale", "cash_withdrawal"}
CASHBOX_OUTGOING_KINDS = {"payment", "expense", "purchase", "sale_return", "cash_deposit"}
PARTY_DEBIT_KINDS = {"sale", "party_debt", "payment", "expense", "petty_out", "outsource_income"}
PARTY_CREDIT_KINDS = {"receipt", "purchase", "party_credit", "outsource_payable"}


def legacy_financial_invoice_ids(organization_id) -> list[int]:
    """Imported invoice mappings are read-only history, not live finance."""
    if not organization_id:
        return []
    # Kept as a local import because billing models import this module during
    # model saves, while the legacy audit models live in repairs.
    from repairs.legacy_import_models import LegacyImportMapping

    return [
        int(target_pk)
        for target_pk in LegacyImportMapping.objects.filter(
            organization_id=organization_id,
            entity_type="invoice",
            target_app="billing",
            target_model__iexact="invoice",
        ).values_list("target_pk", flat=True)
        if str(target_pk).isdigit()
    ]


def live_financial_invoices(organization_id):
    """Return invoice rows that may affect current financial balances."""
    return Invoice.all_objects.filter(organization_id=organization_id).exclude(
        pk__in=legacy_financial_invoice_ids(organization_id)
    )


def is_legacy_financial_invoice(invoice) -> bool:
    if not getattr(invoice, "pk", None) or not getattr(invoice, "organization_id", None):
        return False
    return invoice.pk in legacy_financial_invoice_ids(invoice.organization_id)


def _phone_digits(value) -> str:
    translated = str(value or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    return re.sub(r"\D", "", translated)


def _iran_phone_variants(value) -> set[str]:
    digits = _phone_digits(value)
    if not digits:
        return set()
    local = digits
    if digits.startswith("0098"):
        local = "0" + digits[4:]
    elif digits.startswith("98"):
        local = "0" + digits[2:]
    elif digits.startswith("9") and len(digits) == 10:
        local = "0" + digits
    variants = {digits, local}
    if local.startswith("0") and len(local) >= 10:
        variants.update({local[1:], "98" + local[1:], "0098" + local[1:]})
    return {item for item in variants if item}


def _compact_phone_expression(field_name):
    expression = F(field_name)
    for old in (" ", "+", "-", "(", ")", ".", "/"):
        expression = Replace(expression, Value(old), Value(""))
    return expression


def invoice_open_amount(invoice) -> Decimal:
    if invoice is None:
        return ZERO
    value = (
        Decimal(invoice.total_cost or 0)
        - Decimal(invoice.discount_amount or 0)
        - Decimal(invoice.deposit_amount or 0)
        - Decimal(invoice.paid_amount or 0)
    )
    # A paid invoice cannot remain a debtor, but a real overpayment remains a
    # customer credit and must not disappear from the accounting balance.
    return min(value, ZERO) if invoice.is_paid else value


def _signed_total(queryset, positive_kinds, negative_kinds) -> Decimal:
    value = queryset.aggregate(
        total=Coalesce(
            Sum(
                Case(
                    When(kind__in=positive_kinds, then=F("amount")),
                    When(kind__in=negative_kinds, then=-F("amount")),
                    default=Value(ZERO),
                    output_field=MONEY_FIELD,
                )
            ),
            Value(ZERO),
            output_field=MONEY_FIELD,
        )
    )["total"]
    return Decimal(value or 0)


def ledger_bank_balance(bank: BankAccount, *, as_of=None) -> Decimal:
    queryset = FinancialTransaction.all_objects.filter(
        organization_id=bank.organization_id,
        bank_id=bank.pk,
    )
    if as_of is not None:
        queryset = queryset.filter(transaction_date__lte=as_of)
    return Decimal(bank.opening_balance or 0) + _signed_total(
        queryset,
        INCOMING_KINDS,
        OUTGOING_KINDS,
    )


def ledger_petty_balance(fund: PettyCashFund, *, as_of=None) -> Decimal:
    queryset = FinancialTransaction.all_objects.filter(
        organization_id=fund.organization_id,
        petty_cash_id=fund.pk,
    )
    if as_of is not None:
        queryset = queryset.filter(transaction_date__lte=as_of)
    return Decimal(fund.opening_balance or 0) + _signed_total(
        queryset,
        {"petty_in"},
        {"petty_out"},
    )


def ledger_cash_balance(cash_box: CashBox, *, as_of=None) -> Decimal:
    queryset = FinancialTransaction.all_objects.filter(
        organization_id=cash_box.organization_id,
        cash_box_id=cash_box.pk,
    )
    reconciliations = CashBoxReconciliation.all_objects.filter(
        organization_id=cash_box.organization_id,
        cash_box_id=cash_box.pk,
        adjustment_applied=True,
    )
    if as_of is not None:
        queryset = queryset.filter(transaction_date__lte=as_of)
        reconciliations = reconciliations.filter(reconciliation_date__lte=as_of)
    adjustment = reconciliations.aggregate(
        total=Coalesce(Sum("difference"), Value(ZERO), output_field=MONEY_FIELD)
    )["total"] or ZERO
    return Decimal(cash_box.opening_balance or 0) + _signed_total(
        queryset,
        CASHBOX_INCOMING_KINDS,
        CASHBOX_OUTGOING_KINDS,
    ) + Decimal(adjustment or 0)


def _invoice_party_for_phone(phone):
    """Return the operational party for equivalent Iranian phone formats.

    ``09...``, ``+98...``, ``0098...`` and legacy ``9...`` forms are treated
    as the same number. Imported ``ledger_only`` rows remain independent.
    """
    variants = _iran_phone_variants(phone)
    if not variants:
        return None
    qs = AccountParty.objects.filter(ledger_only=False).annotate(
        _phone_compact=_compact_phone_expression("phone")
    ).filter(_phone_compact__in=variants)
    for kind in ("customer", "colleague"):
        party = qs.filter(kind=kind).order_by("id").first()
        if party:
            return party
    return qs.order_by("id").first()


def _party_ledger_total(queryset) -> Decimal:
    """Return the signed sub-ledger movement for a counterparty.

    Positive means the party owes the workshop; negative means the workshop
    owes the party. Cash/card purchases and sales are already settled and must
    not create a second receivable/payable merely because a party is attached.
    Only the credit portion of inventory purchase/sale affects the party ledger.
    """
    value = queryset.aggregate(
        total=Coalesce(
            Sum(
                Case(
                    When(kind="sale", method="credit", then=F("amount")),
                    When(kind="purchase", method="credit", then=-F("amount")),
                    When(kind="sale_return", method="credit", then=-F("amount")),
                    When(kind__in={"party_debt", "payment", "expense", "petty_out", "outsource_income"}, then=F("amount")),
                    When(kind__in={"receipt", "party_credit", "outsource_payable"}, then=-F("amount")),
                    default=Value(ZERO),
                    output_field=MONEY_FIELD,
                )
            ),
            Value(ZERO),
            output_field=MONEY_FIELD,
        )
    )["total"]
    return Decimal(value or 0)


def ledger_party_balance(party: AccountParty) -> Decimal:
    # A one-time legacy-person review deliberately makes the approved balance
    # authoritative.  Those rows are marked ``ledger_only`` and their snapshot
    # must not be rebuilt from pre-review invoices/transactions, otherwise an
    # old open invoice can silently resurrect a debt that the workshop settled
    # during review.
    if party.ledger_only and party.balance_is_initialized:
        return Decimal(party.current_balance or 0)
    manual = _party_ledger_total(
        FinancialTransaction.all_objects.filter(
            organization_id=party.organization_id,
            party_id=party.pk,
            invoice__isnull=True,
        )
    )
    invoice_total = ZERO
    if party.phone and not party.ledger_only:
        raw_balance = F("total_cost") - F("discount_amount") - F("deposit_amount") - F("paid_amount")
        invoice_balance = Case(
            When(is_paid=True, then=Least(raw_balance, Value(ZERO))),
            default=raw_balance,
            output_field=MONEY_FIELD,
        )
        phone_variants = _iran_phone_variants(party.phone)
        invoice_qs = live_financial_invoices(party.organization_id)
        if phone_variants:
            invoice_qs = invoice_qs.annotate(
                _customer_phone_compact=_compact_phone_expression("repair__device__customer__phone")
            ).filter(_customer_phone_compact__in=phone_variants)
        else:
            invoice_qs = invoice_qs.none()
        invoice_total = invoice_qs.aggregate(
            total=Coalesce(Sum(invoice_balance), Value(ZERO), output_field=MONEY_FIELD)
        )["total"] or ZERO
    return Decimal(party.opening_balance or 0) + Decimal(invoice_total or 0) + manual


def _write_snapshot(model, pk, balance, last_transaction_id=None):
    model.all_objects.filter(pk=pk).update(
        current_balance=balance,
        balance_updated_at=timezone.now(),
        balance_last_transaction_id=last_transaction_id,
        balance_is_initialized=True,
    )


def rebuild_balance_object(obj, *, write=True) -> Decimal:
    if isinstance(obj, BankAccount):
        balance = ledger_bank_balance(obj)
        tx_qs = FinancialTransaction.all_objects.filter(organization_id=obj.organization_id, bank_id=obj.pk)
    elif isinstance(obj, PettyCashFund):
        balance = ledger_petty_balance(obj)
        tx_qs = FinancialTransaction.all_objects.filter(organization_id=obj.organization_id, petty_cash_id=obj.pk)
    elif isinstance(obj, CashBox):
        balance = ledger_cash_balance(obj)
        tx_qs = FinancialTransaction.all_objects.filter(organization_id=obj.organization_id, cash_box_id=obj.pk)
    elif isinstance(obj, AccountParty):
        balance = ledger_party_balance(obj)
        tx_qs = FinancialTransaction.all_objects.filter(organization_id=obj.organization_id, party_id=obj.pk)
    else:
        raise TypeError(f"Unsupported financial balance object: {type(obj)!r}")
    last_id = tx_qs.aggregate(value=Max("id"))["value"]
    if write:
        _write_snapshot(type(obj), obj.pk, balance, last_id)
        obj.current_balance = balance
        obj.balance_last_transaction_id = last_id
        obj.balance_updated_at = timezone.now()
        obj.balance_is_initialized = True
    return balance


def _apply_delta(model, pk, delta, transaction_id):
    if not pk or not delta:
        return
    with transaction.atomic():
        row = model.all_objects.select_for_update().get(pk=pk)
        if not row.balance_is_initialized:
            rebuild_balance_object(row, write=True)
            return
        model.all_objects.filter(pk=pk).update(
            current_balance=F("current_balance") + Decimal(delta),
            balance_updated_at=timezone.now(),
            balance_last_transaction_id=transaction_id,
        )


def transaction_balance_contribution(values) -> dict[tuple[type, int], Decimal]:
    kind = values.get("kind")
    method = values.get("method") or "cash"
    amount = Decimal(values.get("amount") or 0)
    result = {}
    bank_id = values.get("bank_id")
    if bank_id:
        result[(BankAccount, bank_id)] = amount if kind in INCOMING_KINDS else -amount if kind in OUTGOING_KINDS else ZERO
    petty_id = values.get("petty_cash_id")
    if petty_id:
        result[(PettyCashFund, petty_id)] = amount if kind == "petty_in" else -amount if kind == "petty_out" else ZERO
    cash_box_id = values.get("cash_box_id")
    if cash_box_id:
        result[(CashBox, cash_box_id)] = amount if kind in CASHBOX_INCOMING_KINDS else -amount if kind in CASHBOX_OUTGOING_KINDS else ZERO
    party_id = values.get("party_id")
    invoice_id = values.get("invoice_id")
    # Live invoices are normally mirrored into an operational party by
    # ``sync_invoice_balance``.  A reviewed legacy party is intentionally
    # excluded from that mirror so that imported invoices cannot revive an
    # old balance.  Its *new* invoice-linked receipt/debt transactions must,
    # however, still update the approved snapshot.
    include_invoice_linked_party_tx = bool(
        party_id
        and invoice_id
        and AccountParty.all_objects.filter(pk=party_id, ledger_only=True).exists()
    )
    if party_id and (not invoice_id or include_invoice_linked_party_tx):
        if kind == "sale":
            party_delta = amount if method == "credit" else ZERO
        elif kind == "purchase":
            party_delta = -amount if method == "credit" else ZERO
        elif kind == "sale_return":
            party_delta = -amount if method == "credit" else ZERO
        elif kind in PARTY_DEBIT_KINDS:
            party_delta = amount
        elif kind in PARTY_CREDIT_KINDS:
            party_delta = -amount
        else:
            party_delta = ZERO
        result[(AccountParty, party_id)] = party_delta
    return result


def sync_transaction_balances(transaction_row, old_values=None):
    changes = {}
    if old_values:
        for key, value in transaction_balance_contribution(old_values).items():
            changes[key] = changes.get(key, ZERO) - value
    new_values = {
        "kind": transaction_row.kind,
        "method": transaction_row.method,
        "amount": transaction_row.amount,
        "bank_id": transaction_row.bank_id,
        "petty_cash_id": transaction_row.petty_cash_id,
        "cash_box_id": transaction_row.cash_box_id,
        "party_id": transaction_row.party_id,
        "invoice_id": transaction_row.invoice_id,
    }
    for key, value in transaction_balance_contribution(new_values).items():
        changes[key] = changes.get(key, ZERO) + value
    for (model, pk), delta in changes.items():
        _apply_delta(model, pk, delta, transaction_row.pk)


def reverse_transaction_balances(transaction_row):
    values = {
        "kind": transaction_row.kind,
        "method": transaction_row.method,
        "amount": transaction_row.amount,
        "bank_id": transaction_row.bank_id,
        "petty_cash_id": transaction_row.petty_cash_id,
        "cash_box_id": transaction_row.cash_box_id,
        "party_id": transaction_row.party_id,
        "invoice_id": transaction_row.invoice_id,
    }
    for (model, pk), delta in transaction_balance_contribution(values).items():
        _apply_delta(model, pk, -delta, transaction_row.pk)


def sync_invoice_balance(invoice, previous_open_amount=ZERO, previous_phone=""):
    # A migrated invoice remains visible in its customer file, but an edit or
    # an import-side save must never resurrect it in the current sub-ledger.
    if is_legacy_financial_invoice(invoice):
        return
    new_amount = invoice_open_amount(invoice)
    new_phone = getattr(getattr(getattr(invoice.repair, "device", None), "customer", None), "phone", "")
    with transaction.atomic():
        if previous_phone and previous_phone == new_phone:
            party = _invoice_party_for_phone(new_phone)
            if party:
                party = AccountParty.objects.select_for_update().get(pk=party.pk)
                _apply_delta(AccountParty, party.pk, new_amount - Decimal(previous_open_amount or 0), None)
            return
        if previous_phone:
            old_party = _invoice_party_for_phone(previous_phone)
            if old_party:
                old_party = AccountParty.objects.select_for_update().get(pk=old_party.pk)
                _apply_delta(AccountParty, old_party.pk, -Decimal(previous_open_amount or 0), None)
        if new_phone:
            new_party = _invoice_party_for_phone(new_phone)
            if new_party:
                new_party = AccountParty.objects.select_for_update().get(pk=new_party.pk)
                _apply_delta(AccountParty, new_party.pk, new_amount, None)


def rebuild_all_balances(*, organization_id, account_id=None, batch_size=500, write=True):
    results = []
    model_querysets = [
        (BankAccount, BankAccount.all_objects.filter(organization_id=organization_id).order_by("id")),
        (PettyCashFund, PettyCashFund.all_objects.filter(organization_id=organization_id).order_by("id")),
        (CashBox, CashBox.all_objects.filter(organization_id=organization_id).order_by("id")),
        (AccountParty, AccountParty.all_objects.filter(organization_id=organization_id).order_by("id")),
    ]
    for model, queryset in model_querysets:
        if account_id:
            queryset = queryset.filter(pk=account_id)
        for obj in queryset.iterator(chunk_size=batch_size):
            ledger_value = rebuild_balance_object(obj, write=False)
            snapshot = Decimal(obj.current_balance or 0)
            difference = ledger_value - snapshot
            results.append((model.__name__, obj.pk, ledger_value, snapshot, difference))
            if write and (difference or not obj.balance_is_initialized):
                rebuild_balance_object(obj, write=True)
    return results
