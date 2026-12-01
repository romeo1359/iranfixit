from django.core.management.base import BaseCommand
from django.db import connection, transaction


RELATION_UPDATES = [
    ("devices_device", "customers_customer", "customer_id"),
    ("repairs_repair", "devices_device", "device_id"),
    ("billing_invoice", "repairs_repair", "repair_id"),
    ("repairs_customerrepairrequest", "repairs_repair", "repair_id"),
    ("repairs_repairissuecost", "repairs_repair", "repair_id"),
    ("repairs_repairnotification", "repairs_repair", "repair_id"),
    ("repairs_repairfeedback", "repairs_repair", "repair_id"),
    ("billing_paymenttransaction", "repairs_repair", "repair_id"),
]


class Command(BaseCommand):
    help = "Repair organization_id drift by following tenant-owned parent relationships."

    def _table_columns(self, table):
        with connection.cursor() as cursor:
            try:
                return {column.name for column in connection.introspection.get_table_description(cursor, table)}
            except Exception:
                return set()

    def _update_relation(self, child, parent, fk_column):
        tables = set(connection.introspection.table_names())
        if child not in tables or parent not in tables:
            return 0
        child_columns = self._table_columns(child)
        parent_columns = self._table_columns(parent)
        if not {"organization_id", fk_column}.issubset(child_columns) or "organization_id" not in parent_columns:
            return 0
        quote = connection.ops.quote_name
        sql = f"""
            UPDATE {quote(child)} AS child
               SET organization_id = parent.organization_id
              FROM {quote(parent)} AS parent
             WHERE child.{quote(fk_column)} = parent.id
               AND parent.organization_id IS NOT NULL
               AND child.organization_id IS DISTINCT FROM parent.organization_id
        """
        with connection.cursor() as cursor:
            cursor.execute(sql)
            return cursor.rowcount

    def _repair_current_schema(self):
        changed = 0
        with transaction.atomic():
            for child, parent, fk_column in RELATION_UPDATES:
                changed += self._update_relation(child, parent, fk_column)
            # Financial rows may be rooted in either an invoice, a repair issue,
            # or a direct party. Apply the strongest source first.
            changed += self._update_relation("billing_financialtransaction", "repairs_repairissuecost", "repair_issue_cost_id")
            changed += self._update_relation("billing_financialtransaction", "billing_invoice", "invoice_id")
            changed += self._update_relation("billing_financialtransaction", "billing_accountparty", "party_id")
        return changed

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            self.stdout.write(self.style.WARNING("Tenant relationship reconciliation is only required in PostgreSQL mode."))
            return

        from django_tenants.utils import schema_context
        from saas.models import Organization

        with schema_context("public"):
            schema_names = list(
                Organization.objects.exclude(schema_name="")
                .values_list("schema_name", flat=True)
                .distinct()
            )
        total = 0
        for schema_name in schema_names:
            with schema_context(schema_name):
                changed = self._repair_current_schema()
            total += changed
            self.stdout.write(f"schema={schema_name} changed={changed}")
        self.stdout.write(self.style.SUCCESS(
            f"Tenant relationship reconciliation completed: schemas={len(schema_names)} changed={total}"
        ))
