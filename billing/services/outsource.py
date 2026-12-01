"""Accounting bridge for workshop-to-workshop outsourcing.

The shared/public outsourcing row stores only schema-local transaction ids. The
actual ledger rows stay inside each workshop schema, preserving tenant
isolation. Posting is idempotent by WorkshopOutsourceJob.public_id.
"""
from __future__ import annotations

from decimal import Decimal
import re

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from billing.models import AccountParty, BankAccount, CardReader, CashBox, FinancialTransaction
from billing.services.ledger import post_financial_transaction
from saas.services import operational_schema_for_organization, tenant_schema_context


def _money(value):
    return Decimal(value or 0).quantize(Decimal("0.01"))


def external_workshop_party(*, local_organization_id, external_organization):
    """Return one ledger-only counterparty bound to a shared Organization id."""
    if not local_organization_id or not getattr(external_organization, "pk", None):
        raise ValidationError("سازمان طرفین واسپاری برای ثبت حسابداری مشخص نیست.")
    defaults = {
        "name": external_organization.name,
        "phone": external_organization.phone or "",
        "kind": "colleague",
        "ledger_only": True,
    }
    party, _created = AccountParty.all_objects.update_or_create(
        organization_id=local_organization_id,
        external_organization_id=external_organization.pk,
        defaults=defaults,
    )
    return party


def _target_receivable_party(*, target_organization, source_organization):
    """Use the target workshop's existing colleague ledger when it unambiguously
    represents the source workshop owner; otherwise keep the dedicated external
    workshop sub-ledger.

    Matching is deliberately scoped by tenant, colleague role, and normalized
    phone. A source organization's public phone is not sufficient to merge into
    a customer/supplier account or an ambiguous duplicate.
    """
    raw_phone = str(getattr(source_organization, "phone", "") or "").strip()
    translated = raw_phone.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    digits = re.sub(r"\D", "", translated)
    local = digits
    if digits.startswith("0098"):
        local = "0" + digits[4:]
    elif digits.startswith("98"):
        local = "0" + digits[2:]
    elif digits.startswith("9") and len(digits) == 10:
        local = "0" + digits
    phone_variants = {digits, local}
    if local.startswith("0") and len(local) >= 10:
        phone_variants.update({local[1:], "98" + local[1:], "0098" + local[1:]})
    phone_variants.discard("")
    if phone_variants:
        candidates = list(
            AccountParty.all_objects.filter(
                organization_id=target_organization.pk,
                phone__in=phone_variants,
                kind="colleague",
                external_organization_id__isnull=True,
            ).order_by("id")[:2]
        )
        if len(candidates) == 1:
            return candidates[0]
    return external_workshop_party(
        local_organization_id=target_organization.pk,
        external_organization=source_organization,
    )


def post_outsource_financial_entries(*, job, source_organization, target_organization, source_issue_cost_id=None):
    """Post source payable + target receivable and return schema/id metadata.

    Positive AccountParty balance means the party owes the workshop. Therefore:
    * source workshop: outsource_payable => negative balance (we owe target)
    * target workshop: outsource_income => positive balance (source owes us)

    Dedicated kinds keep service outsourcing out of inventory purchase/sale
    reports while preserving the correct counterparty sub-ledger movement.
    """
    amount = _money(job.target_cost_toman)
    if amount <= 0:
        raise ValidationError("هزینه واسپاری برای ثبت حسابداری باید بیشتر از صفر باشد.")
    source_schema = operational_schema_for_organization(source_organization)
    target_schema = operational_schema_for_organization(target_organization)
    if not source_schema or not target_schema:
        raise ValidationError("schema عملیاتی یکی از تعمیرگاه‌های واسپاری مشخص نیست.")

    source_key = f"outsource:{job.public_id}:source-payable"
    target_key = f"outsource:{job.public_id}:target-receivable"
    description = f"واسپاری قبض {job.source_repair_code} بین {source_organization.name} و {target_organization.name}"

    with tenant_schema_context(source_schema):
        source_party = external_workshop_party(
            local_organization_id=source_organization.pk,
            external_organization=target_organization,
        )
        source_tx, _ = post_financial_transaction(
            organization_id=source_organization.pk,
            idempotency_key=source_key,
            kind="outsource_payable",
            amount=amount,
            method="credit",
            party=source_party,
            repair_issue_cost_id=source_issue_cost_id,
            description=f"هزینه {description}",
            document_date=timezone.localdate().isoformat(),
        )

    with tenant_schema_context(target_schema):
        target_party = _target_receivable_party(
            target_organization=target_organization,
            source_organization=source_organization,
        )
        target_tx, _ = post_financial_transaction(
            organization_id=target_organization.pk,
            idempotency_key=target_key,
            kind="outsource_income",
            amount=amount,
            method="credit",
            party=target_party,
            description="بابت واسپاری",
            document_date=timezone.localdate().isoformat(),
        )

    return {
        "source_schema_name": source_schema,
        "target_schema_name": target_schema,
        "source_financial_transaction_id": source_tx.pk,
        "target_financial_transaction_id": target_tx.pk,
    }


@transaction.atomic
def reclassify_outsource_receivable_to_colleague(*, job, source_organization, target_organization):
    """Move a posted destination receivable from its external-workshop party
    into the source owner's unique colleague sub-ledger without changing the
    recognized outsource income or deleting the original financial document.

    The two idempotent correction documents preserve the audit trail and make
    retries safe: credit the old external sub-ledger, debit the colleague.
    """
    if job.source_organization_id != source_organization.pk or job.target_organization_id != target_organization.pk:
        raise ValidationError("سازمان‌های واسپاری با سند موردنظر مطابقت ندارند.")
    target_schema = job.target_schema_name or operational_schema_for_organization(target_organization)
    if not target_schema or not job.target_financial_transaction_id:
        raise ValidationError("سند مالی مقصد یا فضای عملیاتی واسپاری مشخص نیست.")

    with tenant_schema_context(target_schema):
        original = FinancialTransaction.all_objects.select_for_update(of=("self",)).filter(
            pk=job.target_financial_transaction_id,
            organization_id=target_organization.pk,
            idempotency_key=f"outsource:{job.public_id}:target-receivable",
            kind="outsource_income",
        ).select_related("party").first()
        if not original or not original.party_id:
            raise ValidationError("سند درآمد واسپاری مقصد پیدا نشد یا طرف حساب ندارد.")
        if original.party.external_organization_id != source_organization.pk:
            raise ValidationError("طرف حساب فعلی سند با تعمیرگاه مبدأ واسپاری تطابق ندارد.")

        target_party = _target_receivable_party(
            target_organization=target_organization,
            source_organization=source_organization,
        )
        if target_party.pk == original.party_id:
            return {"changed": False, "party_id": target_party.pk}
        if target_party.external_organization_id is not None:
            raise ValidationError("طرف حساب مقصد به‌صورت مبهم به تعمیرگاه دیگری متصل است.")

        amount = _money(original.amount)
        document_date = original.transaction_date.isoformat()
        reverse_key = f"outsource:{job.public_id}:target-party-reclass:external"
        debit_key = f"outsource:{job.public_id}:target-party-reclass:colleague"
        prior_reverse = FinancialTransaction.all_objects.filter(
            organization_id=target_organization.pk, idempotency_key=reverse_key
        ).first()
        prior_debit = FinancialTransaction.all_objects.filter(
            organization_id=target_organization.pk, idempotency_key=debit_key
        ).first()
        if prior_reverse or prior_debit:
            if not prior_reverse or not prior_debit:
                raise ValidationError("اصلاح واسپاری ناقص است؛ برای جلوگیری از ثبت دوباره نیاز به بررسی دارد.")
            if (
                prior_reverse.party_id != original.party_id
                or prior_debit.party_id != target_party.pk
                or _money(prior_reverse.amount) != amount
                or _money(prior_debit.amount) != amount
            ):
                raise ValidationError("سند اصلاح واسپاری با وضعیت فعلی طرف حساب سازگار نیست.")
            return {"changed": False, "party_id": target_party.pk, "amount": amount}
        post_financial_transaction(
            organization_id=target_organization.pk,
            idempotency_key=reverse_key,
            kind="party_credit",
            amount=amount,
            method="credit",
            party=original.party,
            description="اصلاح زیرحساب واسپاری",
            document_date=document_date,
        )
        post_financial_transaction(
            organization_id=target_organization.pk,
            idempotency_key=debit_key,
            kind="party_debt",
            amount=amount,
            method="credit",
            party=target_party,
            description="بابت واسپاری",
            document_date=document_date,
        )
        return {"changed": True, "party_id": target_party.pk, "amount": amount}


def _settlement_assets(*, method, account_id, organization_id):
    account_id = int(account_id or 0)
    if not account_id or not organization_id:
        raise ValidationError("برای روش پرداخت انتخاب‌شده، حساب مالی فعال انتخاب کنید.")
    if method == "cash":
        account = CashBox.all_objects.filter(
            pk=account_id, organization_id=organization_id, is_active=True
        ).first()
        if not account:
            raise ValidationError("صندوق انتخاب‌شده فعال یا متعلق به این تعمیرگاه نیست.")
        return {"cash_box": account}
    if method == "card":
        account = CardReader.all_objects.select_related("bank").filter(
            pk=account_id, organization_id=organization_id, is_active=True
        ).first()
        if not account:
            raise ValidationError("کارت‌خوان انتخاب‌شده فعال یا متعلق به این تعمیرگاه نیست.")
        return {"card_reader": account, "bank": account.bank}
    if method == "transfer":
        account = BankAccount.all_objects.filter(
            pk=account_id, organization_id=organization_id, is_active=True
        ).first()
        if not account:
            raise ValidationError("حساب بانکی انتخاب‌شده فعال یا متعلق به این تعمیرگاه نیست.")
        return {"bank": account}
    raise ValidationError("روش تسویه واسپاری معتبر نیست.")


def validate_outsource_settlement_account(*, method, account_id, organization_id):
    """Validate an account selection inside the caller's own tenant schema."""
    return _settlement_assets(method=method, account_id=account_id, organization_id=organization_id)


@transaction.atomic
def post_outsource_settlement(*, job, source_organization, target_organization, target_account_id, confirmed_by):
    """Mirror one confirmed full settlement into both workshop ledgers atomically.

    The source selects and locks in its outgoing account before sending a payment
    request. The target chooses its own incoming account when confirming receipt.
    No ledger movement is posted until the target confirms, and both rows share a
    stable idempotency key so a retried POST cannot double-settle the debt.
    """
    if job.status != "finalized" or job.target_result != "success":
        raise ValidationError("فقط واسپاری تعمیر موفق و نهایی‌شده قابل تسویه است.")
    if job.settlement_status != "requested":
        raise ValidationError("درخواست تسویه فعال و در انتظار تأیید مقصد نیست.")
    if job.source_organization_id != source_organization.pk or job.target_organization_id != target_organization.pk:
        raise ValidationError("سازمان‌های طرف تسویه با پرونده واسپاری مطابقت ندارند.")
    amount = _money(job.target_cost_toman)
    if amount <= 0:
        raise ValidationError("مبلغ بدهی واسپاری باید بیشتر از صفر باشد.")
    method = job.settlement_method
    source_schema = job.source_schema_name or operational_schema_for_organization(source_organization)
    target_schema = job.target_schema_name or operational_schema_for_organization(target_organization)
    if not source_schema or not target_schema:
        raise ValidationError("فضای عملیاتی یکی از تعمیرگاه‌های طرف تسویه مشخص نیست.")

    with tenant_schema_context(source_schema):
        source_assets = _settlement_assets(
            method=method,
            account_id=job.source_settlement_account_id,
            organization_id=source_organization.pk,
        )
        source_party = external_workshop_party(
            local_organization_id=source_organization.pk,
            external_organization=target_organization,
        )
        source_tx, _ = post_financial_transaction(
            organization_id=source_organization.pk,
            idempotency_key=f"outsource:{job.public_id}:settlement-source",
            kind="payment",
            amount=amount,
            method=method,
            party=source_party,
            description=f"تسویه واسپاری قبض {job.source_repair_code} با {target_organization.name}",
            document_date=timezone.localdate().isoformat(),
            **source_assets,
        )

    with tenant_schema_context(target_schema):
        target_assets = _settlement_assets(
            method=method,
            account_id=target_account_id,
            organization_id=target_organization.pk,
        )
        target_party = external_workshop_party(
            local_organization_id=target_organization.pk,
            external_organization=source_organization,
        )
        target_tx, _ = post_financial_transaction(
            organization_id=target_organization.pk,
            idempotency_key=f"outsource:{job.public_id}:settlement-target",
            kind="receipt",
            amount=amount,
            method=method,
            party=target_party,
            description=f"دریافت تسویه واسپاری قبض {job.source_repair_code} از {source_organization.name}",
            document_date=timezone.localdate().isoformat(),
            **target_assets,
        )

    return {
        "source_schema_name": source_schema,
        "target_schema_name": target_schema,
        "source_transaction_id": source_tx.pk,
        "target_transaction_id": target_tx.pk,
        "confirmed_by_id": getattr(confirmed_by, "pk", None),
    }
