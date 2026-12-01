from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand
from django.db import connection
from django.db.models import Q
from django.utils import timezone
from datetime import timedelta

from repairs.sms_reconciliation import reconcile_notification
from repairs.sms_worker_schemas import schemas_with_pending_rows, sms_capable_schemas
from saas.models import Organization


class Command(BaseCommand):
    help = "Reconcile queued/failed SMS rows with provider delivery reports."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)
        parser.add_argument("--schema", default="")
        parser.add_argument("--force", action="store_true")

    def handle(self, *args, **options):
        limit = max(1, int(options["limit"]))
        schema = (options.get("schema") or "").strip()
        tenants = Organization.objects.filter(status__in=["trial", "active"]).exclude(schema_name="")
        if schema:
            tenants = tenants.filter(schema_name=schema)
        organizations = list(tenants.order_by("id"))
        organizations_by_schema = {item.schema_name: item for item in organizations}
        if connection.vendor == "postgresql":
            capable = set(sms_capable_schemas())
            selected_schemas = [item for item in organizations_by_schema if item in capable]
            selected_schemas = schemas_with_pending_rows(selected_schemas, reconciliation=True)
        else:
            capable = set(organizations_by_schema)
            selected_schemas = list(organizations_by_schema)[:1]
        total = 0
        skipped = len(organizations) - len(organizations_by_schema.keys() & capable)
        for schema_name in selected_schemas:
            tenant = organizations_by_schema[schema_name]
            key = f"iranfixit:sms-reconcile:{tenant.schema_name}"
            if not options["force"] and cache.get(key):
                continue
            cache.set(key, True, 8)
            if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.vendor == "postgresql":
                from django_tenants.utils import schema_context
                with schema_context(tenant.schema_name):
                    total += self._run(limit)
            else:
                total += self._run(limit)
        self.stdout.write(self.style.SUCCESS(f"SMS delivery reconciliation completed. rows={total} skipped={skipped}"))

    def _run(self, limit):
        from repairs.models import RepairNotification, SmsProviderSetting
        provider = SmsProviderSetting.current()
        now = timezone.now()
        pending_due = Q(delivery_status="submitted") & (
            Q(provider_status_checked_at__isnull=True)
            | Q(provider_status_checked_at__lte=now - timedelta(seconds=30))
        )
        failed_due = Q(delivery_status="failed") & (
            Q(provider_status_checked_at__isnull=True)
            | Q(provider_status_checked_at__lte=now - timedelta(minutes=5))
        )
        uncharged_sent = Q(delivery_status="sent", wallet_charged_at__isnull=True)
        rows = list(
            RepairNotification.all_objects.filter(
                pending_due | failed_due | uncharged_sent,
                channel="sms",
                created_at__gte=now - timedelta(days=2),
                sent_at__lte=now - timedelta(seconds=30),
            )
            .exclude(provider_message_id="")
            .select_related("repair")
            .order_by("-created_at")[:limit]
        )
        for row in rows:
            reconcile_notification(row, provider, force=False)
        return len(rows)
