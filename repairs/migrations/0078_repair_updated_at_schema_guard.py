from django.db import migrations


def ensure_repair_updated_at_column(apps, schema_editor):
    """Repair tenant schemas where 0077 is recorded but the physical column is absent."""
    if schema_editor.connection.vendor != "postgresql":
        return

    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = current_schema()
                  AND table_name = 'repairs_repair'
            ), EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'repairs_repair'
                  AND column_name = 'updated_at'
            )
            """
        )
        table_exists, column_exists = cursor.fetchone()
        if not table_exists or column_exists:
            return
        cursor.execute(
            "ALTER TABLE repairs_repair "
            "ADD COLUMN updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP"
        )
        cursor.execute(
            "ALTER TABLE repairs_repair ALTER COLUMN updated_at DROP DEFAULT"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS repairs_repair_updated_at_idx "
            "ON repairs_repair (updated_at)"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0077_repair_updated_at"),
    ]

    operations = [
        migrations.RunPython(
            ensure_repair_updated_at_column,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
