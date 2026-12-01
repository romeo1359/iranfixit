from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Max, Min
from django.utils.dateparse import parse_date

from billing.models import FinancialTransaction
from billing.services.summaries import rebuild_summary_range

from ._financial_base import add_tenant_arguments, organization_schema, selected_organizations


class Command(BaseCommand):
    help = "Verify or explicitly rebuild daily/monthly financial summaries."

    def add_arguments(self, parser):
        add_tenant_arguments(parser)
        parser.add_argument("--apply", action="store_true", help="Persist corrections (default is dry-run)")
        parser.add_argument("--dry-run", action="store_true", help="Explicitly verify without writing (the default)")
        parser.add_argument("--date-from", help="ISO date; defaults to the tenant's first transaction")
        parser.add_argument("--date-to", help="ISO date; defaults to the tenant's last transaction")
        parser.add_argument("--batch-size", type=int, default=500, help="Reserved for operational consistency")

    def handle(self, *args, **options):
        if options["apply"] and options["dry_run"]:
            raise CommandError("Use either --apply or --dry-run, not both.")
        explicit_from = self._date(options.get("date_from"), "--date-from")
        explicit_to = self._date(options.get("date_to"), "--date-to")
        write = bool(options["apply"])
        changed = 0
        checked = 0
        for organization in selected_organizations(
            tenant=options.get("tenant"), all_tenants=options["all_tenants"]
        ):
            with organization_schema(organization) as schema_name, transaction.atomic():
                tx = FinancialTransaction.all_objects.filter(organization_id=organization.pk)
                bounds = tx.aggregate(first=Min("transaction_date"), last=Max("transaction_date"))
                date_from = explicit_from or bounds["first"]
                date_to = explicit_to or bounds["last"]
                if not date_from or not date_to:
                    self.stdout.write(f"[{schema_name} org={organization.pk}] no transactions")
                    continue
                if date_from > date_to:
                    raise CommandError("--date-from must be on or before --date-to")
                rows = rebuild_summary_range(
                    date_from,
                    date_to,
                    organization_id=organization.pk,
                    write=write,
                )
                row_changes = sum(1 for _, _, current, expected in rows if current != expected)
                checked += len(rows)
                changed += row_changes
                self.stdout.write(
                    f"[{schema_name} org={organization.pk}] {date_from}..{date_to} checked={len(rows)} different={row_changes}"
                )
        mode = "APPLIED" if write else "DRY-RUN"
        self.stdout.write(self.style.SUCCESS(f"{mode}: checked={checked} different={changed}"))

    @staticmethod
    def _date(value, option):
        if not value:
            return None
        parsed = parse_date(value)
        if not parsed:
            raise CommandError(f"{option} must be an ISO date (YYYY-MM-DD)")
        return parsed
