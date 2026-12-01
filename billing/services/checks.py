from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from billing.models import AccountParty, BankAccount, Check, CheckBook
from billing.services.ledger import post_financial_transaction


@dataclass(frozen=True)
class CheckTransitionResult:
    check: Check
    accounting_entries: tuple[int, ...] = ()


def _require_positive(amount):
    value = Decimal(amount or 0)
    if value <= 0:
        raise ValidationError("مبلغ چک باید بیشتر از صفر باشد.")
    return value


def _party(pk):
    obj = AccountParty.objects.filter(pk=pk).first()
    if not obj:
        raise ValidationError("طرف حساب انتخاب‌شده معتبر نیست.")
    return obj


def receive_check(*, party_id, number, owner_national_id, bank_name, amount, received_date, due_date, recipient_national_id, description):
    amount = _require_positive(amount)
    party = _party(party_id)
    with transaction.atomic():
        check = Check.objects.create(
            number=number,
            owner_name=party.name,
            owner_national_id=owner_national_id,
            bank_name=bank_name,
            amount=amount,
            received_date=received_date,
            due_date=due_date,
            recipient_national_id=recipient_national_id,
            party=party,
            status="received",
            description=description,
        )
        tx, _ = post_financial_transaction(
            organization=check.organization,
            idempotency_key=f"check:{check.pk}:receive",
            kind="receipt",
            amount=amount,
            method="check",
            party=party,
            description=f"دریافت چک از {party.name} شماره {check.number} بابت: {description}",
            document_date=received_date,
        )
        Check.all_objects.filter(pk=check.pk).update(origin_transaction=tx)
        check.origin_transaction = tx
        return CheckTransitionResult(check, (tx.pk,))


def issue_check(*, checkbook_id, party_id, manual_number, recipient_national_id, amount, issued_date, due_date, issued_reason):
    amount = _require_positive(amount)
    party = _party(party_id)
    with transaction.atomic():
        checkbook = (
            CheckBook.objects.select_for_update()
            .select_related("bank", "bank__bank_ref")
            .filter(pk=checkbook_id, is_active=True)
            .first()
        )
        if not checkbook or not checkbook.bank_id or not checkbook.bank.is_active:
            raise ValidationError("دسته‌چک باید به یک حساب بانکی فعال در همین فضای کاری متصل باشد.")
        number = (manual_number or "").strip()
        if number:
            if not number.isdigit():
                raise ValidationError("شماره چک صادره باید عددی باشد.")
            if checkbook.start_number and checkbook.start_number.isdigit() and int(number) < int(checkbook.start_number):
                raise ValidationError("شماره چک قبل از محدوده این دسته‌چک است.")
            if checkbook.end_number and checkbook.end_number.isdigit() and int(number) > int(checkbook.end_number):
                raise ValidationError("شماره چک بعد از محدوده این دسته‌چک است.")
            if Check.objects.filter(checkbook=checkbook, number=number).exists():
                raise ValidationError("این شماره قبلاً از همین دسته‌چک استفاده شده است.")
            if checkbook.next_number == number:
                checkbook.consume_next_number()
        else:
            number = checkbook.consume_next_number()
        if not number:
            raise ValidationError("شماره چک مشخص نیست؛ شماره بعدی دسته‌چک را تنظیم کنید.")
        if Check.objects.filter(checkbook=checkbook, number=number).exists():
            raise ValidationError("این شماره قبلاً از همین دسته‌چک استفاده شده است.")
        bank_title = checkbook.bank.bank_ref.name if checkbook.bank.bank_ref_id else checkbook.bank.name
        check = Check.objects.create(
            number=number,
            owner_name=checkbook.bank.name,
            bank_name=bank_title,
            issued_to_name=party.name,
            issued_reason=issued_reason,
            amount=amount,
            issued_date=issued_date,
            due_date=due_date,
            recipient_national_id=recipient_national_id,
            party=party,
            bank=checkbook.bank,
            checkbook=checkbook,
            status="issued",
            description=issued_reason,
        )
        # Issuing the cheque settles/reduces the counterparty payable now, but
        # the bank must not move until the cheque actually clears.
        tx, _ = post_financial_transaction(
            organization=check.organization,
            idempotency_key=f"check:{check.pk}:issue",
            kind="payment",
            amount=amount,
            method="check",
            party=party,
            description=f"صدور چک شماره {number} بابت: {issued_reason}",
            document_date=issued_date,
        )
        Check.all_objects.filter(pk=check.pk).update(origin_transaction=tx)
        check.origin_transaction = tx
        return CheckTransitionResult(check, (tx.pk,))


def spend_received_check(*, check_id, spent_to_id, spent_date, spent_note):
    spent_to = _party(spent_to_id)
    with transaction.atomic():
        check = Check.objects.select_for_update().filter(pk=check_id, status="received").first()
        if not check:
            raise ValidationError("فقط چک دریافتیِ در جریان قابل واگذاری است.")
        tx, _ = post_financial_transaction(
            organization=check.organization,
            idempotency_key=f"check:{check.pk}:spend",
            kind="payment",
            amount=check.amount,
            method="check",
            party=spent_to,
            description=f"واگذاری چک دریافتی شماره {check.number} بابت: {spent_note}",
            document_date=spent_date,
        )
        check.spent_to = spent_to
        check.spent_date = spent_date
        check.spent_note = spent_note
        check.status = "spent"
        check.transfer_transaction = tx
        check.save(update_fields=["spent_to", "spent_date", "spent_note", "status", "transfer_transaction"])
        return CheckTransitionResult(check, (tx.pk,))



def spend_received_check_for_purchase(*, check_id, spent_to_id, spent_date, spent_note, inventory_invoice, description, document_number="", settlement_group=None):
    """Use a third-party received cheque as immediate settlement of a purchase.

    The purchase row is the source document and intentionally has no bank. With
    method=check it records the purchase volume without creating supplier debt;
    the cheque asset itself leaves the workshop through the status transition.
    """
    spent_to = _party(spent_to_id)
    with transaction.atomic():
        check = Check.objects.select_for_update().filter(pk=check_id, status="received").first()
        if not check:
            raise ValidationError("یکی از چک‌های انتخاب‌شده قبلاً تعیین تکلیف شده است.")
        tx, _ = post_financial_transaction(
            organization=check.organization,
            idempotency_key=f"check:{check.pk}:purchase-spend:{getattr(inventory_invoice, 'pk', '')}",
            kind="purchase",
            amount=check.amount,
            method="check",
            party=spent_to,
            inventory_invoice=inventory_invoice,
            description=description,
            document_date=spent_date,
            document_number=document_number,
            settlement_group=settlement_group,
        )
        check.spent_to = spent_to
        check.spent_date = spent_date
        check.spent_note = spent_note
        check.status = "spent"
        check.transfer_transaction = tx
        check.save(update_fields=["spent_to", "spent_date", "spent_note", "status", "transfer_transaction"])
        return CheckTransitionResult(check, (tx.pk,))

def clear_check(*, check_id, cleared_date, deposit_bank_id=None):
    with transaction.atomic():
        check = (
            # Lock only the cheque row. PostgreSQL rejects FOR UPDATE against
            # nullable sides of the LEFT OUTER JOINs generated by
            # select_related() for optional bank/party links.
            Check.objects.select_for_update(of=("self",))
            .select_related("bank", "party", "spent_to")
            .filter(pk=check_id, status__in=["received", "issued", "spent"])
            .first()
        )
        if not check:
            raise ValidationError("این چک قبلاً تعیین تکلیف شده یا برای وصول معتبر نیست.")
        previous_status = check.status
        tx = None
        update_fields = ["status", "cleared_date"]
        if previous_status == "received":
            bank = BankAccount.objects.filter(pk=deposit_bank_id, is_active=True).first()
            if not bank:
                raise ValidationError("برای وصول چک دریافتی، حساب بانکی مقصد الزامی است.")
            tx, _ = post_financial_transaction(
                organization=check.organization,
                idempotency_key=f"check:{check.pk}:clear:bank-in",
                kind="receipt",
                amount=check.amount,
                method="check",
                bank=bank,
                description=f"وصول چک دریافتی شماره {check.number} در حساب {bank.name}",
                document_date=cleared_date,
            )
            check.bank = bank
            update_fields.append("bank")
        elif previous_status == "issued":
            if not check.bank_id:
                raise ValidationError("حساب بانکی چک صادره مشخص نیست.")
            tx, _ = post_financial_transaction(
                organization=check.organization,
                idempotency_key=f"check:{check.pk}:clear:bank-out",
                kind="payment",
                amount=check.amount,
                method="check",
                bank=check.bank,
                description=f"پاس شدن چک صادره شماره {check.number}",
                document_date=cleared_date,
            )
        # A third-party cheque that was spent has already settled the supplier
        # and never belongs to our bank. Its later clearing is status-only.
        check.status = "cashed"
        check.cleared_date = cleared_date
        if tx:
            check.clear_transaction = tx
            update_fields.append("clear_transaction")
        check.save(update_fields=update_fields)
        return CheckTransitionResult(check, (tx.pk,) if tx else ())


def bounce_check(*, check_id, returned_date, reason):
    with transaction.atomic():
        check = (
            Check.objects.select_for_update()
            .select_related("party", "spent_to")
            .filter(pk=check_id, status__in=["received", "issued", "spent"])
            .first()
        )
        if not check:
            raise ValidationError("این چک قبلاً تعیین تکلیف شده یا برای برگشت معتبر نیست.")
        previous_status = check.status
        tx_ids = []
        owner_tx = None
        counterparty_tx = None

        if previous_status in {"received", "spent"}:
            if not check.party_id:
                raise ValidationError("طرف حساب اولیه چک مشخص نیست؛ ابتدا مالک چک را تعیین کنید.")
            owner_tx, _ = post_financial_transaction(
                organization=check.organization,
                idempotency_key=f"check:{check.pk}:bounce:owner-debit",
                kind="party_debt",
                amount=check.amount,
                method="check",
                party=check.party,
                description=f"بازگشت بدهی بابت برگشت چک شماره {check.number}: {reason}",
                document_date=returned_date,
            )
            tx_ids.append(owner_tx.pk)

        if previous_status == "issued":
            if not check.party_id:
                raise ValidationError("گیرنده چک صادره مشخص نیست.")
            # The issued cheque had reduced our payable to this party. Since it
            # bounced, that payable must come back (credit balance), not turn the
            # recipient into our debtor.
            counterparty_tx, _ = post_financial_transaction(
                organization=check.organization,
                idempotency_key=f"check:{check.pk}:bounce:issued-party-credit",
                kind="party_credit",
                amount=check.amount,
                method="check",
                party=check.party,
                description=f"بازگشت بدهی به گیرنده بابت برگشت چک صادره شماره {check.number}: {reason}",
                document_date=returned_date,
            )
            tx_ids.append(counterparty_tx.pk)
        elif previous_status == "spent":
            if not check.spent_to_id:
                raise ValidationError("دریافت‌کننده چک واگذارشده مشخص نیست.")
            # Spending the third-party cheque had reduced our payable to the
            # recipient. A bounce restores that payable as a party credit.
            counterparty_tx, _ = post_financial_transaction(
                organization=check.organization,
                idempotency_key=f"check:{check.pk}:bounce:spent-party-credit",
                kind="party_credit",
                amount=check.amount,
                method="check",
                party=check.spent_to,
                description=f"بازگشت بدهی به دریافت‌کننده بابت برگشت چک واگذارشده شماره {check.number}: {reason}",
                document_date=returned_date,
            )
            tx_ids.append(counterparty_tx.pk)

        check.status = "returned"
        check.returned_date = returned_date
        check.return_reason = reason
        check.debt_transaction = owner_tx
        check.bounce_counterparty_transaction = counterparty_tx
        check.save(update_fields=[
            "status", "returned_date", "return_reason", "debt_transaction",
            "bounce_counterparty_transaction",
        ])
        return CheckTransitionResult(check, tuple(tx_ids))


def return_bounced_check_to_owner(*, check_id, returned_to_owner_date, note):
    with transaction.atomic():
        check = Check.objects.select_for_update().filter(pk=check_id, status="returned").first()
        if not check:
            raise ValidationError("فقط چک برگشتی را می‌توان به صاحب آن تحویل داد.")
        check.status = "returned_to_owner"
        check.returned_to_owner_date = returned_to_owner_date
        check.returned_to_owner_note = note
        check.save(update_fields=["status", "returned_to_owner_date", "returned_to_owner_note"])
        return CheckTransitionResult(check)
