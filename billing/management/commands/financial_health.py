from __future__ import annotations

from decimal import Decimal
from time import perf_counter

from django.core.management.base import BaseCommand
from django.db import connection
from django.db.models import Max, Min, Sum
from django.db.models.functions import Coalesce

from billing.models import (
    AccountParty,
    BankAccount,
    FinancialDailySummary,
    FinancialTransaction,
    PettyCashFund,
)
from billing.services.balances import rebuild_all_balances

from ._financial_base import add_tenant_arguments, organization_schema, selected_organizations


class Command(BaseCommand):
    help = "Report financial volume, derived-data coverage and sampled balance mismatches without writing."

    def add_arguments(self, parser):
        add_tenant_arguments(parser)
        parser.add_argument("--sample-size", type=int, default=100)

    def handle(self, *args, **options):
        failures = 0
        for organization in selected_organizations(
            tenant=options.get("tenant"), all_tenants=options["all_tenants"]
        ):
            with organization_schema(organization) as schema_name:
                tx = FinancialTransaction.all_objects.filter(organization_id=organization.pk)
                bounds = tx.aggregate(first=Min("transaction_date"), last=Max("transaction_date"))
                transaction_count = tx.count()
                summary_rows = FinancialDailySummary.all_objects.filter(
                    organization_id=organization.pk
                )
                summary_count = summary_rows.aggregate(value=Coalesce(Sum("transaction_count"), 0))["value"]
                uninitialized = sum(
                    model.all_objects.filter(
                        organization_id=organization.pk,
                        balance_is_initialized=False,
                    ).count()
                    for model in (BankAccount, PettyCashFund, AccountParty)
                )
                rows = rebuild_all_balances(
                    organization_id=organization.pk,
                    batch_size=max(1, min(options["sample_size"], 5000)),
                    write=False,
                )[: max(0, options["sample_size"])]
                mismatches = [row for row in rows if abs(row[4]) > Decimal("0.01")]
                expected_indexes = {
                    "fintx_org_date_id_idx",
                    "fintx_kind_date_id_idx",
                    "fintx_bank_date_id_idx",
                    "fintx_petty_date_id_idx",
                }
                with connection.cursor() as cursor:
                    constraints = connection.introspection.get_constraints(
                        cursor,
                        FinancialTransaction._meta.db_table,
                    )
                actual_indexes = {name for name, details in constraints.items() if details.get("index")}
                missing_indexes = sorted(expected_indexes - actual_indexes)
                latest_started = perf_counter()
                list(tx.order_by("-transaction_date", "-id").values_list("id", flat=True)[:50])
                latest_ms = (perf_counter() - latest_started) * 1000
                summary_started = perf_counter()
                summary_rows.order_by("-date").values_list("date", "transaction_count").first()
                summary_ms = (perf_counter() - summary_started) * 1000
                failures += int(bool(mismatches or uninitialized or summary_count != transaction_count or missing_indexes))
                self.stdout.write(
                    f"[{schema_name} org={organization.pk}] transactions={transaction_count} "
                    f"range={bounds['first']}..{bounds['last']} summary_transactions={summary_count} "
                    f"uninitialized={uninitialized} sampled_mismatches={len(mismatches)} "
                    f"latest50_ms={latest_ms:.2f} summary_ms={summary_ms:.2f} "
                    f"missing_indexes={missing_indexes or '-'}"
                )
        if failures:
            self.stdout.write(self.style.WARNING(f"HEALTH WARNING: tenants_with_findings={failures}"))
        else:
            self.stdout.write(self.style.SUCCESS("HEALTH OK"))
