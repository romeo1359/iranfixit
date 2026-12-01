from django.core.management.base import BaseCommand
from django.db import connection
from django_tenants.utils import schema_context

from repairs.imei_history import imei_history_hash, repair_history_key
from repairs.models import Repair, RepairIssueCost
from saas.models import Organization, PlatformCatalogItem, PlatformRepairImeiHistory
from saas.services import public_schema_context


class Command(BaseCommand):
    help = "Build/update the privacy-minimal cross-tenant IMEI repair history index."

    def handle(self, *args, **options):
        with public_schema_context():
            organizations = list(Organization.objects.exclude(schema_name="public").values_list("id", "schema_name"))
            issue_labels = {
                str(item.canonical_id): item.name
                for item in PlatformCatalogItem.objects.filter(item_type="customer_issue", is_active=True)
            }
            with connection.cursor() as cursor:
                cursor.execute("SELECT table_schema, table_name, column_name FROM information_schema.columns WHERE table_schema NOT IN ('information_schema', 'pg_catalog') AND table_name IN ('repairs_repair', 'devices_device', 'repairs_repairissuecost')")
                catalog_columns = {}
                for schema, table, column in cursor.fetchall():
                    catalog_columns.setdefault(schema, {}).setdefault(table, set()).add(column)
        required_repair = {"id", "organization_id", "device_id", "status", "repair_result", "created_at"}
        required_device = {"id", "imei", "brand", "model", "marketing_name"}
        organizations = [
            (org_id, schema) for org_id, schema in organizations
            if required_repair.issubset(catalog_columns.get(schema, {}).get("repairs_repair", set()))
            and required_device.issubset(catalog_columns.get(schema, {}).get("devices_device", set()))
        ]
        total = 0
        for organization_id, schema_name in organizations:
            count = 0
            last_pk = 0
            while True:
                with schema_context(schema_name):
                    repairs = list(
                        Repair.all_objects.filter(organization_id=organization_id, pk__gt=last_pk)
                        .select_related("device")
                        .only("pk", "organization_id", "status", "repair_result", "created_at", "device__imei", "device__brand", "device__model", "device__marketing_name")
                        .order_by("pk")[:300]
                    )
                    issue_map = {}
                    issue_columns = catalog_columns.get(schema_name, {}).get("repairs_repairissuecost", set())
                    if repairs and {"repair_id", "canonical_issue_uuid"}.issubset(issue_columns):
                        issue_rows = RepairIssueCost.objects.filter(repair_id__in=[row.pk for row in repairs]).exclude(canonical_issue_uuid__isnull=True).values_list("repair_id", "canonical_issue_uuid")
                        for repair_id, issue_uuid in issue_rows:
                            issue_map.setdefault(repair_id, []).append(str(issue_uuid))
                if not repairs:
                    break
                last_pk = repairs[-1].pk
                batch = []
                for repair in repairs:
                    digest = imei_history_hash(getattr(repair.device, "imei", ""))
                    if not digest:
                        continue
                    canonical_issues = list(dict.fromkeys(issue_map.get(repair.pk, [])))
                    issue_label = "، ".join(dict.fromkeys(issue_labels[value] for value in canonical_issues if value in issue_labels))[:320]
                    device = repair.device
                    label = " ".join(filter(None, [device.brand, getattr(device, "marketing_name", "") or device.model])).strip()[:180]
                    batch.append(PlatformRepairImeiHistory(
                        imei_hash=digest,
                        repair_key=repair_history_key(schema_name, repair.pk),
                        device_label=label,
                        issue_label=issue_label,
                        status_label=repair.get_status_display()[:40],
                        result_label=repair.get_repair_result_display()[:40],
                        occurred_at=repair.created_at,
                    ))
                if batch:
                    with public_schema_context():
                        PlatformRepairImeiHistory.objects.bulk_create(
                            batch, batch_size=300, update_conflicts=True,
                            unique_fields=["repair_key"],
                            update_fields=["imei_hash", "device_label", "issue_label", "status_label", "result_label", "occurred_at", "updated_at"],
                        )
                    count += len(batch)
            total += count
            self.stdout.write(f"{schema_name}: {count} IMEI records indexed")
        self.stdout.write(self.style.SUCCESS(f"Finished: {total} anonymized repair records indexed across {len(organizations)} organizations."))
