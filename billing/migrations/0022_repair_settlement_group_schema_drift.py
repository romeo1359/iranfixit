from django.db import migrations


def repair_settlement_group_schema_drift(apps, schema_editor):
    """Repair tenant schemas where migration history and the physical table drifted.

    Some upgraded installations recorded billing.0021 while the
    ``settlement_group`` column was not present in one or more tenant schemas.
    This operation is deliberately PostgreSQL-only; SQLite is used by the local
    test suite and already receives the field from the normal 0021 migration.
    """
    if schema_editor.connection.vendor != "postgresql":
        return

    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = current_schema()
                  AND table_name = 'billing_financialtransaction'
            ), EXISTS (
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'billing_financialtransaction'
                  AND column_name = 'settlement_group'
            )
            """
        )
        table_exists, column_exists = cursor.fetchone()
        if not table_exists or column_exists:
            return
        cursor.execute(
            "ALTER TABLE billing_financialtransaction "
            "ADD COLUMN settlement_group uuid NULL"
        )
        cursor.execute(
            "CREATE INDEX billing_financialtransaction_settlement_group_repair_idx "
            "ON billing_financialtransaction (settlement_group)"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0021_financialtransaction_settlement_group"),
    ]

    operations = [
        migrations.RunPython(
            repair_settlement_group_schema_drift,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
