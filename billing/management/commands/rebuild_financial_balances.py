from __future__ import annotations

from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from billing.services.balances import rebuild_all_balances

from ._financial_base import add_tenant_arguments, organization_schema, selected_organizations


class Command(BaseCommand):
    help = "Verify or explicitly rebuild bank, petty-cash and party balance snapshots."

    def add_arguments(self, parser):
        add_tenant_arguments(parser)
        parser.add_argument("--apply", action="store_true", help="Persist corrections (default is dry-run)")
        parser.add_argument("--dry-run", action="store_true", help="Explicitly verify without writing (the default)")
        parser.add_argument("--verify-only", action="store_true", help="Alias for dry-run verification")
        parser.add_argument("--account", type=int, help="Restrict to this object ID in each balance model")
        parser.add_argument("--batch-size", type=int, default=500)

    def handle(self, *args, **options):
        if options["apply"] and (options["verify_only"] or options["dry_run"]):
            raise CommandError("Use either --apply or --dry-run/--verify-only, not both.")
        write = bool(options["apply"])
        batch_size = max(1, min(options["batch_size"], 5000))
        totals = {"checked": 0, "different": 0, "initialized": 0}
        for organization in selected_organizations(
            tenant=options.get("tenant"), all_tenants=options["all_tenants"]
        ):
            with organization_schema(organization) as schema_name, transaction.atomic():
                rows = rebuild_all_balances(
                    organization_id=organization.pk,
                    account_id=options.get("account"),
                    batch_size=batch_size,
                    write=write,
                )
                different = [row for row in rows if row[4] != Decimal("0")]
                totals["checked"] += len(rows)
                totals["different"] += len(different)
                totals["initialized"] += sum(1 for row in rows if row[3] == 0 and row[2] != 0)
                self.stdout.write(
                    f"[{schema_name} org={organization.pk}] checked={len(rows)} different={len(different)}"
                )
                for model, pk, expected, snapshot, delta in different[:25]:
                    self.stdout.write(
                        f"  {model}#{pk}: snapshot={snapshot} ledger={expected} delta={delta}"
                    )
        mode = "APPLIED" if write else "DRY-RUN"
        self.stdout.write(self.style.SUCCESS(f"{mode}: {totals}"))
