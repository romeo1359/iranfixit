from __future__ import annotations

from django.core.management.base import BaseCommand

from billing.models import Check

from ._financial_base import add_tenant_arguments, organization_schema, selected_organizations


class Command(BaseCommand):
    help = "Parse legacy Jalali check due-date text into the indexed Gregorian date column."

    def add_arguments(self, parser):
        add_tenant_arguments(parser)
        parser.add_argument("--apply", action="store_true", help="Persist parsed dates (default is dry-run)")
        parser.add_argument("--batch-size", type=int, default=1000)

    def handle(self, *args, **options):
        batch_size = max(1, min(options["batch_size"], 5000))
        parsed_total = invalid_total = 0
        for organization in selected_organizations(
            tenant=options.get("tenant"), all_tenants=options["all_tenants"]
        ):
            with organization_schema(organization) as schema_name:
                queryset = Check.all_objects.filter(
                    organization_id=organization.pk,
                    due_date_gregorian__isnull=True,
                ).only("id", "due_date", "due_date_gregorian").order_by("id")
                pending = []
                parsed = invalid = 0
                for row in queryset.iterator(chunk_size=batch_size):
                    normalized = Check.normalized_due_date(row.due_date)
                    if normalized:
                        parsed += 1
                        row.due_date_gregorian = normalized
                        pending.append(row)
                    else:
                        invalid += 1
                    if options["apply"] and len(pending) >= batch_size:
                        Check.all_objects.bulk_update(pending, ["due_date_gregorian"], batch_size=batch_size)
                        pending.clear()
                if options["apply"] and pending:
                    Check.all_objects.bulk_update(pending, ["due_date_gregorian"], batch_size=batch_size)
                parsed_total += parsed
                invalid_total += invalid
                self.stdout.write(f"[{schema_name} org={organization.pk}] parsed={parsed} invalid={invalid}")
        mode = "APPLIED" if options["apply"] else "DRY-RUN"
        self.stdout.write(self.style.SUCCESS(f"{mode}: parsed={parsed_total} invalid={invalid_total}"))
