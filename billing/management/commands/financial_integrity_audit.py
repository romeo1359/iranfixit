from __future__ import annotations

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import connection
from django.db.models import Count, F, Q

from billing.management.commands._financial_base import add_tenant_arguments, organization_schema, selected_organizations
from billing.date_utils import parse_accounting_date
from billing.models import (
    AccountParty,
    BankAccount,
    Check,
    CheckBook,
    CashBox,
    CashBoxReconciliation,
    FinancialTransaction,
    FiscalYear,
    Invoice,
    InventoryInvoice,
    InventoryInvoiceLine,
    PaymentTransaction,
    PersonalPaymentTransaction,
    PettyCashFund,
)
from billing.services.balances import rebuild_all_balances


class Command(BaseCommand):
    help = "Audit financial balance snapshots, check lifecycle links and tenant-scoped ledger integrity."

    def add_arguments(self, parser):
        add_tenant_arguments(parser)
        parser.add_argument("--fix-derived", action="store_true", help="Rebuild derived balance snapshots only; source documents are never rewritten.")

    def handle(self, *args, **options):
        total_issues = 0
        for organization in selected_organizations(tenant=options.get("tenant"), all_tenants=options.get("all_tenants")):
            with organization_schema(organization):
                issues = []
                invalid_amounts = FinancialTransaction.objects.filter(amount__lte=0).count()
                if invalid_amounts:
                    issues.append(f"transactions amount<=0: {invalid_amounts}")

                valid_kinds = {value for value, _label in FinancialTransaction.KIND}
                valid_methods = {value for value, _label in FinancialTransaction.METHOD}
                invalid_kinds = FinancialTransaction.objects.exclude(kind__in=valid_kinds).count()
                invalid_methods = FinancialTransaction.objects.exclude(method__in=valid_methods).count()
                if invalid_kinds:
                    issues.append(f"transactions with invalid kind: {invalid_kinds}")
                if invalid_methods:
                    issues.append(f"transactions with invalid method: {invalid_methods}")

                missing_organization = FinancialTransaction.all_objects.filter(organization__isnull=True).count()
                wrong_schema_organization = FinancialTransaction.all_objects.exclude(organization_id=organization.pk).count()
                inactive_bank_links = FinancialTransaction.all_objects.filter(
                    organization_id=organization.pk, bank__is_active=False
                ).count()
                cash_or_credit_with_bank = FinancialTransaction.all_objects.filter(
                    organization_id=organization.pk, method__in=["cash", "credit"], bank__isnull=False
                ).count()
                bank_method_without_bank = FinancialTransaction.all_objects.filter(
                    organization_id=organization.pk, method__in=["card", "transfer"], bank__isnull=True
                ).count()
                invalid_petty_charge = FinancialTransaction.all_objects.filter(
                    organization_id=organization.pk, kind="petty_in"
                ).filter(Q(bank__isnull=True) | ~Q(method="transfer")).count()
                if missing_organization:
                    issues.append(f"ledger rows without organization: {missing_organization}")
                if wrong_schema_organization:
                    issues.append(f"ledger rows owned by another organization inside tenant schema: {wrong_schema_organization}")
                if inactive_bank_links:
                    issues.append(f"ledger rows linked to inactive bank accounts: {inactive_bank_links}")
                if cash_or_credit_with_bank:
                    issues.append(f"cash/credit ledger rows unexpectedly linked to bank: {cash_or_credit_with_bank}")
                if bank_method_without_bank:
                    issues.append(f"card/transfer ledger rows without bank: {bank_method_without_bank}")
                if invalid_petty_charge:
                    issues.append(f"petty charges without valid bank transfer source: {invalid_petty_charge}")

                real_cash_kinds = ["receipt", "payment", "expense", "purchase", "sale", "sale_return"]
                cash_without_box = FinancialTransaction.all_objects.filter(
                    organization_id=organization.pk, method="cash", kind__in=real_cash_kinds, cash_box__isnull=True
                ).count()
                invalid_cashbox_usage = FinancialTransaction.all_objects.filter(
                    organization_id=organization.pk, cash_box__isnull=False
                ).exclude(
                    Q(method="cash", kind__in=real_cash_kinds)
                    | Q(method="transfer", kind__in=["cash_withdrawal", "cash_deposit"])
                ).count()
                invalid_cash_transfers = FinancialTransaction.all_objects.filter(
                    organization_id=organization.pk, kind__in=["cash_withdrawal", "cash_deposit"]
                ).filter(
                    ~Q(method="transfer")
                    | Q(bank__isnull=True)
                    | Q(cash_box__isnull=True)
                    | Q(party__isnull=False)
                    | Q(invoice__isnull=False)
                    | Q(inventory_invoice__isnull=False)
                    | Q(petty_cash__isnull=False)
                    | Q(card_reader__isnull=False)
                ).count()
                inactive_cashbox_links = FinancialTransaction.all_objects.filter(
                    organization_id=organization.pk, cash_box__is_active=False
                ).count()
                if cash_without_box:
                    issues.append(f"cash ledger rows without physical cash box: {cash_without_box}")
                if invalid_cashbox_usage:
                    issues.append(f"ledger rows with invalid cash-box usage: {invalid_cashbox_usage}")
                if invalid_cash_transfers:
                    issues.append(f"invalid bank/cash-box internal transfers: {invalid_cash_transfers}")
                if inactive_cashbox_links:
                    issues.append(f"ledger rows linked to inactive cash boxes: {inactive_cashbox_links}")

                transaction_date_mismatch = 0
                invalid_document_dates = 0
                for tx in FinancialTransaction.all_objects.filter(organization_id=organization.pk).exclude(document_date="").only(
                    "document_date", "transaction_date"
                ).iterator(chunk_size=1000):
                    try:
                        expected_date = parse_accounting_date(tx.document_date)
                    except Exception:
                        invalid_document_dates += 1
                        continue
                    if expected_date != tx.transaction_date:
                        transaction_date_mismatch += 1
                if invalid_document_dates:
                    issues.append(f"ledger rows with invalid document_date: {invalid_document_dates}")
                if transaction_date_mismatch:
                    issues.append(f"ledger document_date/transaction_date mismatches: {transaction_date_mismatch}")

                missing_party = FinancialTransaction.objects.filter(
                    kind__in=["party_debt", "party_credit"], party__isnull=True
                ).count()
                petty_missing_fund = FinancialTransaction.objects.filter(
                    kind__in=["petty_in", "petty_out"], petty_cash__isnull=True
                ).count()
                petty_on_wrong_kind = FinancialTransaction.objects.exclude(
                    kind__in=["petty_in", "petty_out"]
                ).filter(petty_cash__isnull=False).count()
                invalid_card_reader_method = FinancialTransaction.objects.filter(
                    card_reader__isnull=False
                ).exclude(method="card").count()
                card_reader_bank_mismatch = FinancialTransaction.objects.filter(
                    card_reader__isnull=False,
                    bank__isnull=False,
                ).exclude(bank_id=F("card_reader__bank_id")).count()
                if missing_party:
                    issues.append(f"party debit/credit rows without party: {missing_party}")
                if petty_missing_fund:
                    issues.append(f"petty rows without fund: {petty_missing_fund}")
                if petty_on_wrong_kind:
                    issues.append(f"non-petty rows linked to petty fund: {petty_on_wrong_kind}")
                if invalid_card_reader_method:
                    issues.append(f"card-reader rows with non-card method: {invalid_card_reader_method}")
                if card_reader_bank_mismatch:
                    issues.append(f"card-reader/bank mismatches: {card_reader_bank_mismatch}")

                # FKs should never point to another organization even if a row
                # was inserted by a maintenance script using all_objects.
                cross_party = FinancialTransaction.objects.filter(party__isnull=False).exclude(party__organization_id=F("organization_id")).count()
                cross_bank = FinancialTransaction.objects.filter(bank__isnull=False).exclude(bank__organization_id=F("organization_id")).count()
                if cross_party:
                    issues.append(f"cross-tenant party links: {cross_party}")
                if cross_bank:
                    issues.append(f"cross-tenant bank links: {cross_bank}")
                cross_petty = FinancialTransaction.objects.filter(petty_cash__isnull=False).exclude(petty_cash__organization_id=F("organization_id")).count()
                cross_cashbox = FinancialTransaction.objects.filter(cash_box__isnull=False).exclude(cash_box__organization_id=F("organization_id")).count()
                cross_reader = FinancialTransaction.objects.filter(card_reader__isnull=False).exclude(card_reader__organization_id=F("organization_id")).count()
                cross_invoice = FinancialTransaction.objects.filter(invoice__isnull=False).exclude(invoice__organization_id=F("organization_id")).count()
                cross_inventory_invoice = FinancialTransaction.objects.filter(inventory_invoice__isnull=False).exclude(inventory_invoice__organization_id=F("organization_id")).count()
                cross_fiscal = FinancialTransaction.objects.filter(fiscal_year__isnull=False).exclude(fiscal_year__organization_id=F("organization_id")).count()
                for label, count in (
                    ("cross-tenant petty links", cross_petty),
                    ("cross-tenant cash-box links", cross_cashbox),
                    ("cross-tenant card-reader links", cross_reader),
                    ("cross-tenant invoice links", cross_invoice),
                    ("cross-tenant inventory-invoice links", cross_inventory_invoice),
                    ("cross-tenant fiscal-year links", cross_fiscal),
                ):
                    if count:
                        issues.append(f"{label}: {count}")

                invalid_check_amounts = Check.objects.filter(amount__lte=0).count()
                duplicate_check_numbers = (
                    Check.objects.filter(checkbook__isnull=False)
                    .values("checkbook_id", "number")
                    .annotate(row_count=Count("id"))
                    .filter(row_count__gt=1)
                    .count()
                )
                if invalid_check_amounts:
                    issues.append(f"checks amount<=0: {invalid_check_amounts}")
                if duplicate_check_numbers:
                    issues.append(f"duplicate check numbers inside a checkbook: {duplicate_check_numbers}")
                invalid_checkbooks = CheckBook.all_objects.filter(organization_id=organization.pk).filter(
                    Q(bank__is_active=False) | ~Q(bank__organization_id=organization.pk)
                ).count()
                if invalid_checkbooks:
                    issues.append(f"checkbooks linked to inactive/cross-tenant bank: {invalid_checkbooks}")
                issued_out_of_range = 0
                for check in Check.objects.filter(checkbook__isnull=False, issued_date__gt="").select_related("checkbook").only(
                    "number", "checkbook__start_number", "checkbook__end_number"
                ).iterator(chunk_size=1000):
                    number = (check.number or "").strip()
                    start = (check.checkbook.start_number or "").strip()
                    end = (check.checkbook.end_number or "").strip()
                    if number.isdigit() and start.isdigit() and int(number) < int(start):
                        issued_out_of_range += 1
                    elif number.isdigit() and end.isdigit() and int(number) > int(end):
                        issued_out_of_range += 1
                if issued_out_of_range:
                    issues.append(f"issued check numbers outside checkbook range: {issued_out_of_range}")

                unresolved_received = Check.objects.filter(status="cashed", received_date__gt="", clear_transaction__isnull=True).count()
                unresolved_issued = Check.objects.filter(status="cashed", issued_date__gt="", clear_transaction__isnull=True).count()
                spent_without_link = Check.objects.filter(status="spent", transfer_transaction__isnull=True).count()
                bounced_without_accounting = Check.objects.filter(
                    status__in=["returned", "returned_to_owner"],
                    debt_transaction__isnull=True,
                    bounce_counterparty_transaction__isnull=True,
                ).count()
                if unresolved_received:
                    issues.append(f"cashed received checks without linked bank entry: {unresolved_received}")
                if unresolved_issued:
                    issues.append(f"cashed issued checks without linked bank entry: {unresolved_issued}")
                if spent_without_link:
                    issues.append(f"spent checks without linked settlement entry: {spent_without_link}")
                if bounced_without_accounting:
                    issues.append(f"returned checks without linked reversal entry: {bounced_without_accounting}")

                fiscal_overlap_count = 0
                latest_end = None
                for fiscal_year in FiscalYear.objects.order_by("start_date", "end_date", "id").only("start_date", "end_date"):
                    if latest_end is not None and fiscal_year.start_date <= latest_end:
                        fiscal_overlap_count += 1
                    latest_end = max(latest_end, fiscal_year.end_date) if latest_end is not None else fiscal_year.end_date
                if fiscal_overlap_count:
                    issues.append(f"overlapping fiscal-year periods: {fiscal_overlap_count}")

                invoice_credit_mismatch = 0
                for invoice in Invoice.objects.only(
                    "total_cost", "discount_amount", "deposit_amount", "paid_amount", "credit_amount", "is_paid"
                ).iterator(chunk_size=1000):
                    expected_credit = Decimal("0") if invoice.is_paid else max(
                        Decimal(invoice.total_cost or 0)
                        - Decimal(invoice.discount_amount or 0)
                        - Decimal(invoice.deposit_amount or 0)
                        - Decimal(invoice.paid_amount or 0),
                        Decimal("0"),
                    )
                    if Decimal(invoice.credit_amount or 0) != expected_credit:
                        invoice_credit_mismatch += 1
                if invoice_credit_mismatch:
                    issues.append(f"invoice credit/outstanding mismatches: {invoice_credit_mismatch}")

                legacy_unlinked_deposits = Invoice.objects.filter(
                    deposit_amount__gt=0, deposit_transaction__isnull=True
                ).count()
                invalid_deposit_links = 0
                for invoice in Invoice.objects.filter(deposit_transaction__isnull=False).select_related(
                    "deposit_transaction"
                ).only(
                    "id", "organization_id", "deposit_amount",
                    "deposit_transaction__id", "deposit_transaction__organization_id",
                    "deposit_transaction__invoice_id", "deposit_transaction__kind",
                    "deposit_transaction__method", "deposit_transaction__amount",
                ).iterator(chunk_size=1000):
                    tx = invoice.deposit_transaction
                    if (
                        Decimal(invoice.deposit_amount or 0) <= 0
                        or tx.organization_id != invoice.organization_id
                        or tx.invoice_id != invoice.pk
                        or tx.kind != "receipt"
                        or tx.method not in {"cash", "card", "transfer"}
                        or Decimal(tx.amount or 0) != Decimal(invoice.deposit_amount or 0)
                    ):
                        invalid_deposit_links += 1
                if legacy_unlinked_deposits:
                    issues.append(
                        f"legacy intake deposits requiring payment-method reconciliation: {legacy_unlinked_deposits}"
                    )
                if invalid_deposit_links:
                    issues.append(f"invalid intake-deposit ledger links: {invalid_deposit_links}")

                negative_cash_boxes = CashBox.all_objects.filter(
                    organization_id=organization.pk, current_balance__lt=0
                ).count()
                unapplied_cash_differences = CashBoxReconciliation.all_objects.filter(
                    organization_id=organization.pk, adjustment_applied=False
                ).exclude(difference=0).count()
                cross_reconciliations = CashBoxReconciliation.all_objects.filter(
                    organization_id=organization.pk
                ).exclude(cash_box__organization_id=F("organization_id")).count()
                if negative_cash_boxes:
                    issues.append(f"physical cash boxes with negative cached balance: {negative_cash_boxes}")
                if unapplied_cash_differences:
                    issues.append(f"cash-box reconciliation differences awaiting explicit adjustment/review: {unapplied_cash_differences}")
                if cross_reconciliations:
                    issues.append(f"cross-tenant cash-box reconciliations: {cross_reconciliations}")

                inventory_date_mismatch = 0
                inventory_missing_org = InventoryInvoice.all_objects.filter(organization__isnull=True).count()
                for inv in InventoryInvoice.all_objects.filter(organization_id=organization.pk).exclude(document_date="").only(
                    "document_date", "transaction_date"
                ).iterator(chunk_size=1000):
                    try:
                        if parse_accounting_date(inv.document_date) != inv.transaction_date:
                            inventory_date_mismatch += 1
                    except Exception:
                        inventory_date_mismatch += 1
                if inventory_missing_org:
                    issues.append(f"inventory invoices without organization: {inventory_missing_org}")
                if inventory_date_mismatch:
                    issues.append(f"inventory invoice date mismatches/invalid dates: {inventory_date_mismatch}")

                invalid_inventory_lines = InventoryInvoiceLine.objects.filter(
                    Q(quantity__lte=0) | Q(unit_price__lt=0)
                ).count()
                if invalid_inventory_lines:
                    issues.append(f"invalid inventory invoice lines: {invalid_inventory_lines}")

                invalid_gateway_amounts = PaymentTransaction.objects.filter(amount_toman__lte=0).count()
                invalid_personal_gateway_amounts = PersonalPaymentTransaction.objects.filter(amount_toman__lte=0).count()
                if invalid_gateway_amounts:
                    issues.append(f"gateway transactions amount<=0: {invalid_gateway_amounts}")
                if invalid_personal_gateway_amounts:
                    issues.append(f"personal gateway transactions amount<=0: {invalid_personal_gateway_amounts}")

                if connection.vendor == "postgresql":
                    schema_name = getattr(connection, "schema_name", None)
                    for table_name in ("billing_financialtransaction", "billing_check"):
                        with connection.cursor() as cursor:
                            cursor.execute(
                                """
                                SELECT numeric_precision, numeric_scale
                                FROM information_schema.columns
                                WHERE table_schema = %s AND table_name = %s AND column_name = 'amount'
                                """,
                                [schema_name, table_name],
                            )
                            row = cursor.fetchone()
                        if row and tuple(row) != (18, 2):
                            issues.append(
                                f"database money precision drift {table_name}.amount: numeric({row[0]},{row[1]}) expected numeric(18,2)"
                            )

                balance_rows = rebuild_all_balances(
                    organization_id=organization.pk,
                    write=bool(options.get("fix_derived")),
                )
                drift = [row for row in balance_rows if Decimal(row[4] or 0) != 0]
                if drift:
                    issues.append(f"derived balance drift: {len(drift)}")

                total_issues += len(issues)
                label = f"tenant={organization.pk} {organization.name}"
                if issues:
                    self.stdout.write(self.style.WARNING(label))
                    for item in issues:
                        self.stdout.write(f"  - {item}")
                else:
                    self.stdout.write(self.style.SUCCESS(f"{label}: OK"))
        if total_issues:
            self.stdout.write(self.style.WARNING(f"Audit completed with {total_issues} issue group(s)."))
        else:
            self.stdout.write(self.style.SUCCESS("Financial integrity audit completed with no detected issues."))
