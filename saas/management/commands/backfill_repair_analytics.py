from __future__ import annotations

from datetime import datetime, time

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from saas.analytics.catalog import resolve_catalog_item, validate_catalog_reference
from saas.analytics.observations import _snapshot_issue, sync_repair_observation
from saas.models import Organization
from saas.services import operational_schema_for_organization, public_schema_context, tenant_schema_context


class Command(BaseCommand):
    help = "Idempotently build the public, PII-free repair analytics fact table."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--tenant", help="Organization schema, slug, public UUID or numeric ID")
        parser.add_argument("--limit", type=int)
        parser.add_argument("--batch-size", type=int, default=500)
        parser.add_argument("--since", help="ISO date/datetime applied to RepairIssueCost.updated_at")
        parser.add_argument("--resume", type=int, default=0, help="Resume after this source issue ID")

    def handle(self, *args, **options):
        batch_size = max(1, min(options["batch_size"], 5000))
        limit = options.get("limit")
        since = self._parse_since(options.get("since"))
        with public_schema_context():
            organizations = list(Organization.objects.order_by("id"))
        tenant = (options.get("tenant") or "").strip()
        if tenant:
            organizations = [org for org in organizations if tenant in {str(org.pk), str(org.public_id), org.slug, org.schema_name}]
            if not organizations:
                raise CommandError(f"Tenant not found: {tenant}")

        totals = {"seen": 0, "synced": 0, "eligible": 0, "unmatched_model": 0, "unmatched_issue": 0, "errors": 0}
        remaining = limit
        for organization in organizations:
            if remaining is not None and remaining <= 0:
                break
            schema_name = operational_schema_for_organization(organization) or organization.schema_name or "public"
            seen_before = totals["seen"]
            with tenant_schema_context(schema_name):
                from repairs.models import RepairIssueCost

                qs = RepairIssueCost.all_objects.filter(organization_id=organization.pk, pk__gt=options["resume"])
                if since:
                    qs = qs.filter(updated_at__gte=since)
                qs = qs.select_related("repair__device", "organization").order_by("pk")
                if remaining is not None:
                    qs = qs[:remaining]
                self.stdout.write(f"[{schema_name}] processing")
                for issue_cost in qs.iterator(chunk_size=batch_size):
                    totals["seen"] += 1
                    try:
                        snapshot = _snapshot_issue(issue_cost)
                        totals["eligible"] += int(snapshot["eligible"])
                        model = validate_catalog_reference(snapshot["model_uuid"], "device_model") or resolve_catalog_item(
                            "device_model", snapshot["model"], parent_name=snapshot["brand"], technical_name=snapshot["technical_model"]
                        ).item
                        canonical_issue = validate_catalog_reference(snapshot["issue_uuid"], "customer_issue") or resolve_catalog_item(
                            "customer_issue", snapshot["issue_title"]
                        ).item
                        totals["unmatched_model"] += int(model is None)
                        totals["unmatched_issue"] += int(canonical_issue is None)
                        if not options["dry_run"]:
                            sync_repair_observation(issue_cost)
                            totals["synced"] += 1
                    except Exception as exc:
                        totals["errors"] += 1
                        self.stderr.write(f"[{schema_name}] issue={issue_cost.pk}: {exc}")
            if remaining is not None:
                remaining -= totals["seen"] - seen_before

        mode = "DRY RUN" if options["dry_run"] else "DONE"
        self.stdout.write(self.style.SUCCESS(f"{mode}: " + ", ".join(f"{key}={value}" for key, value in totals.items())))

    @staticmethod
    def _parse_since(value):
        if not value:
            return None
        parsed = parse_datetime(value)
        if parsed:
            return timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed
        parsed_date = parse_date(value)
        if parsed_date:
            return timezone.make_aware(datetime.combine(parsed_date, time.min))
        raise CommandError("--since must be an ISO date or datetime")
