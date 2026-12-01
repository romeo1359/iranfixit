from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from saas.models import Organization


REQUIRED_COLUMNS = (
    ("devices_device", "device_type"),
    ("devices_device", "serial_number"),
    ("billing_financialtransaction", "settlement_group"),
    ("billing_financialtransaction", "repair_issue_cost_id"),
    ("billing_accountparty", "created_at"),
    ("billing_accountparty", "updated_at"),
    ("repairs_repair", "updated_at"),
    ("repairs_inventorypart", "imei"),
    ("repairs_auctionitem", "public_id"),
    ("repairs_auctionitem", "imei_verified"),
    ("repairs_auctionitem", "expert_price_source"),
)
REQUIRED_MIGRATIONS = (
    ("devices", "0023_device_type"),
    ("devices", "0025_device_serial_number"),
    ("devices", "0026_device_schema_guard"),
    ("billing", "0023_accountparty_timestamps"),
    ("billing", "0024_supplier_credit_purchase_ledger"),
    ("billing", "0025_finalize_supplier_credit_purchase_index"),
    ("billing", "0035_account_party_business_roles"),
    ("billing", "0042_cashbox_and_intake_deposit_ledger"),
    ("repairs", "0076_auction_imei_valuation_and_inventory_imei"),
    ("repairs", "0078_repair_updated_at_schema_guard"),
    ("repairs", "0080_auction_expert_price_and_source"),
    ("repairs", "0115_repair_outsourced_status"),
)
SHARED_REQUIRED_COLUMNS = (
    ("saas_auctionvaluationassignment", "auction_public_id"),
    ("saas_auctionvaluationassignment", "assigned_organization_id"),
    ("saas_auctionvaluationassignment", "quality_score"),
    ("saas_auctionvaluationassignment", "viewed_at"),
    ("saas_auctionvaluationassignment", "expires_at"),
    ("saas_auctionvaluationassignment", "admin_note"),
)
SHARED_REQUIRED_MIGRATIONS = (
    ("saas", "0039_auction_valuation_assignment"),
    ("saas", "0040_auction_valuation_tracking_and_parts_seller_role"),
    ("saas", "0041_auction_valuation_quality_score"),
    ("saas", "0056_seed_mobile_accessory_parts"),
    ("saas", "0069_workshop_outsource"),
)


class Command(BaseCommand):
    help = "Verify critical tables, columns, and migrations in every IranFixit tenant schema."

    def handle(self, *args, **options):
        if connection.vendor != "postgresql" or not getattr(settings, "ENABLE_DJANGO_TENANTS", False):
            self.stdout.write(self.style.WARNING("Tenant schema verification is only required for PostgreSQL django-tenants mode."))
            return

        from django_tenants.utils import schema_context

        public_schema = getattr(settings, "PUBLIC_SCHEMA_NAME", "public")
        failures: list[str] = []
        existing_schemas: set[str] = set()
        with schema_context(public_schema):
            with connection.cursor() as cursor:
                cursor.execute("SELECT nspname FROM pg_namespace")
                existing_schemas = {row[0] for row in cursor.fetchall()}
                for table_name, column_name in SHARED_REQUIRED_COLUMNS:
                    cursor.execute(
                        """
                        SELECT EXISTS (
                            SELECT 1 FROM information_schema.columns
                            WHERE table_schema = %s AND table_name = %s AND column_name = %s
                        )
                        """,
                        [public_schema, table_name, column_name],
                    )
                    if not cursor.fetchone()[0]:
                        failures.append(f"{public_schema}: missing shared column {table_name}.{column_name}")
                for app_label, migration_name in SHARED_REQUIRED_MIGRATIONS:
                    cursor.execute(
                        "SELECT EXISTS (SELECT 1 FROM django_migrations WHERE app = %s AND name = %s)",
                        [app_label, migration_name],
                    )
                    if not cursor.fetchone()[0]:
                        failures.append(f"{public_schema}: unapplied shared migration {app_label}.{migration_name}")

            tenants = list(
                Organization.objects.exclude(schema_name="")
                .exclude(schema_name=getattr(settings, "PUBLIC_SCHEMA_NAME", "public"))
                .only("id", "name", "schema_name")
                .order_by("schema_name")
            )

        missing_tenants = [tenant for tenant in tenants if tenant.schema_name not in existing_schemas]
        tenants = [tenant for tenant in tenants if tenant.schema_name in existing_schemas]

        for tenant in tenants:
            schema_name = tenant.schema_name
            try:
                with connection.cursor() as cursor:
                    for table_name, column_name in REQUIRED_COLUMNS:
                        cursor.execute(
                            """
                            SELECT EXISTS (
                                SELECT 1
                                FROM information_schema.columns
                                WHERE table_schema = %s
                                  AND table_name = %s
                                  AND column_name = %s
                            )
                            """,
                            [schema_name, table_name, column_name],
                        )
                        if not cursor.fetchone()[0]:
                            failures.append(f"{schema_name}: missing column {table_name}.{column_name}")

                    cursor.execute(
                        """
                        SELECT EXISTS (
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_schema = %s
                              AND table_name = 'django_migrations'
                        )
                        """,
                        [schema_name],
                    )
                    has_migration_table = cursor.fetchone()[0]

                if not has_migration_table:
                    failures.append(f"{schema_name}: missing django_migrations table")
                    continue

                with schema_context(schema_name):
                    with connection.cursor() as cursor:
                        for app_label, migration_name in REQUIRED_MIGRATIONS:
                            cursor.execute(
                                "SELECT EXISTS (SELECT 1 FROM django_migrations WHERE app = %s AND name = %s)",
                                [app_label, migration_name],
                            )
                            if not cursor.fetchone()[0]:
                                failures.append(f"{schema_name}: unapplied migration {app_label}.{migration_name}")
            except Exception as exc:
                failures.append(f"{schema_name}: verification error: {exc}")

        if failures:
            for failure in failures:
                self.stderr.write(self.style.ERROR(failure))
            raise CommandError(f"Tenant schema verification failed for {len(failures)} item(s).")

        self.stdout.write(self.style.SUCCESS(
            f"Verified public schema and {len(tenants)} existing tenant schema(s); "
            f"skipped {len(missing_tenants)} declared legacy schema(s) that do not exist. "
            "Critical billing, people, repair, auction and inventory schema is healthy."
        ))
