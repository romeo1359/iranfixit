from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction

from billing.management.commands._financial_base import add_tenant_arguments, organization_schema, selected_organizations
from billing.models import Check, FinancialTransaction
from billing.services.ledger import post_financial_transaction


class Command(BaseCommand):
    help = "Audit/repair legacy cheque lifecycle postings without deleting source documents."

    def add_arguments(self, parser):
        add_tenant_arguments(parser)
        parser.add_argument("--fix", action="store_true", help="Apply safe accounting/link repairs. Without this flag the command only reports.")

    def _find_tx(self, check, *, party_id, kinds):
        if not party_id:
            return None
        qs = FinancialTransaction.objects.filter(
            party_id=party_id,
            method="check",
            amount=check.amount,
            kind__in=kinds,
        ).order_by("id")
        by_number = qs.filter(description__icontains=check.number).first()
        return by_number or qs.first()

    def handle(self, *args, **options):
        do_fix = bool(options["fix"])
        grand = {"checked": 0, "changed": 0, "warnings": 0}
        for organization in selected_organizations(tenant=options.get("tenant"), all_tenants=options.get("all_tenants")):
            stats = {"checked": 0, "changed": 0, "warnings": 0}
            with organization_schema(organization):
                for check in Check.objects.select_related("party", "spent_to", "bank", "origin_transaction", "transfer_transaction", "debt_transaction", "bounce_counterparty_transaction").order_by("id").iterator(chunk_size=250):
                    stats["checked"] += 1
                    is_issued = bool(check.issued_date or check.checkbook_id)
                    is_spent = bool(check.spent_to_id or check.spent_date)
                    changed = False
                    with transaction.atomic():
                        # Link the historical source document when it can be
                        # identified unambiguously enough by party/amount/type.
                        if not check.origin_transaction_id:
                            if is_issued:
                                origin = self._find_tx(check, party_id=check.party_id, kinds=["payment"])
                            else:
                                origin = self._find_tx(check, party_id=check.party_id, kinds=["receipt"])
                            if origin and do_fix:
                                check.origin_transaction = origin
                                changed = True

                        if is_spent and not check.transfer_transaction_id:
                            transfer = self._find_tx(check, party_id=check.spent_to_id, kinds=["payment", "purchase"])
                            if transfer and do_fix:
                                check.transfer_transaction = transfer
                                changed = True

                        # A third-party cheque never withdraws from the
                        # workshop bank when it is handed to a supplier.
                        transfer = check.transfer_transaction
                        if transfer and is_spent and transfer.bank_id:
                            stats["warnings"] += 1
                            if do_fix:
                                transfer.bank = None
                                transfer.save(update_fields=["bank"], _allow_immutable_update=True)
                                changed = True

                        if check.status == "cashed":
                            if is_spent:
                                # Clearing happens outside our bank.
                                pass
                            elif is_issued:
                                origin = check.origin_transaction
                                if origin and origin.bank_id:
                                    # Legacy rows combined counterparty settlement
                                    # and bank clearing. Preserve the final amount,
                                    # but link it as the clearing source for audit.
                                    if not check.clear_transaction_id and do_fix:
                                        check.clear_transaction = origin
                                        changed = True
                                elif check.bank_id and not check.clear_transaction_id and do_fix:
                                    tx, _ = post_financial_transaction(
                                        organization=check.organization,
                                        idempotency_key=f"check:{check.pk}:legacy-clear:bank-out",
                                        kind="payment", amount=check.amount, method="check", bank=check.bank,
                                        description=f"ترمیم پاس شدن چک صادره شماره {check.number}",
                                        document_date=check.cleared_date,
                                    )
                                    check.clear_transaction = tx
                                    changed = True
                            else:
                                if check.bank_id and not check.clear_transaction_id and do_fix:
                                    tx, _ = post_financial_transaction(
                                        organization=check.organization,
                                        idempotency_key=f"check:{check.pk}:legacy-clear:bank-in",
                                        kind="receipt", amount=check.amount, method="check", bank=check.bank,
                                        description=f"ترمیم وصول چک دریافتی شماره {check.number}",
                                        document_date=check.cleared_date,
                                    )
                                    check.clear_transaction = tx
                                    changed = True
                                elif not check.bank_id:
                                    stats["warnings"] += 1

                        if check.status in {"issued"} and is_issued:
                            # Legacy issue posting reduced bank before maturity.
                            origin = check.origin_transaction
                            if origin and origin.bank_id:
                                stats["warnings"] += 1
                                if do_fix:
                                    origin.bank = None
                                    origin.save(update_fields=["bank"], _allow_immutable_update=True)
                                    changed = True

                        if check.status in {"returned", "returned_to_owner"}:
                            if is_issued:
                                reversal = check.bounce_counterparty_transaction or check.debt_transaction
                                if reversal and reversal.kind != "party_credit":
                                    stats["warnings"] += 1
                                    if do_fix:
                                        reversal.kind = "party_credit"
                                        reversal.save(update_fields=["kind"], _allow_immutable_update=True)
                                        changed = True
                                if not reversal and check.party_id and do_fix:
                                    reversal, _ = post_financial_transaction(
                                        organization=check.organization,
                                        idempotency_key=f"check:{check.pk}:legacy-bounce:issued-credit",
                                        kind="party_credit", amount=check.amount, method="check", party=check.party,
                                        description=f"ترمیم برگشت چک صادره شماره {check.number}",
                                        document_date=check.returned_date,
                                    )
                                    changed = True
                                if reversal and do_fix:
                                    check.bounce_counterparty_transaction = reversal
                                    check.debt_transaction = None
                                    changed = True
                                origin = check.origin_transaction
                                if origin and origin.bank_id:
                                    if do_fix:
                                        origin.bank = None
                                        origin.save(update_fields=["bank"], _allow_immutable_update=True)
                                        changed = True
                            else:
                                owner_debt = check.debt_transaction
                                if not owner_debt and check.party_id and do_fix:
                                    owner_debt, _ = post_financial_transaction(
                                        organization=check.organization,
                                        idempotency_key=f"check:{check.pk}:legacy-bounce:owner-debit",
                                        kind="party_debt", amount=check.amount, method="check", party=check.party,
                                        description=f"ترمیم برگشت چک دریافتی شماره {check.number}",
                                        document_date=check.returned_date,
                                    )
                                    check.debt_transaction = owner_debt
                                    changed = True
                                if is_spent:
                                    reversal = check.bounce_counterparty_transaction
                                    if not reversal and check.spent_to_id and do_fix:
                                        reversal, _ = post_financial_transaction(
                                            organization=check.organization,
                                            idempotency_key=f"check:{check.pk}:legacy-bounce:spent-credit",
                                            kind="party_credit", amount=check.amount, method="check", party=check.spent_to,
                                            description=f"ترمیم برگشت چک واگذارشده شماره {check.number}",
                                            document_date=check.returned_date,
                                        )
                                        check.bounce_counterparty_transaction = reversal
                                        changed = True

                        if changed and do_fix:
                            check.save(update_fields=[
                                "origin_transaction", "transfer_transaction", "clear_transaction",
                                "debt_transaction", "bounce_counterparty_transaction",
                            ])
                            stats["changed"] += 1
                    # end atomic
            for key in grand:
                grand[key] += stats[key]
            label = f"tenant={organization.pk} {organization.name}: checked={stats['checked']} changed={stats['changed']} warnings={stats['warnings']}"
            self.stdout.write(self.style.SUCCESS(label) if not stats["warnings"] else self.style.WARNING(label))
        mode = "fixed" if do_fix else "audit-only"
        self.stdout.write(self.style.SUCCESS(f"check accounting {mode}: {grand}"))
