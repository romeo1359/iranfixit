# Compatibility migration for projects that already merged device identity state
# but still miss one or more physical DB columns.

from django.db import migrations


def ensure_device_identity_columns(apps, schema_editor):
    Device = apps.get_model("devices", "Device")
    table = Device._meta.db_table
    with schema_editor.connection.cursor() as cursor:
        existing = {
            col.name
            for col in schema_editor.connection.introspection.get_table_description(cursor, table)
        }
    for field_name in ("tac", "technical_model", "marketing_name"):
        if field_name not in existing:
            schema_editor.add_field(Device, Device._meta.get_field(field_name))


class Migration(migrations.Migration):

    dependencies = [
        ("devices", "0004_merge_device_identity_fields"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(ensure_device_identity_columns, migrations.RunPython.noop),
            ],
            state_operations=[],
        )
    ]
