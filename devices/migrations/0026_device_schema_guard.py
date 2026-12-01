from django.db import migrations


def repair_missing_device_columns(apps, schema_editor):
    """Repair restored/legacy tenant schemas whose migration history drifted.

    Some local PostgreSQL backups were restored with a django_migrations table
    newer than the physical devices_device table.  Normal migrate then believes
    device_type/serial_number already exist and leaves the tenant unusable.
    This guard is deliberately idempotent and only adds fields that are truly
    absent in the currently selected schema.
    """

    Device = apps.get_model("devices", "Device")
    connection = schema_editor.connection
    table_name = Device._meta.db_table

    with connection.cursor() as cursor:
        table_names = set(connection.introspection.table_names(cursor))
        if table_name not in table_names:
            return
        columns = {
            col.name
            for col in connection.introspection.get_table_description(cursor, table_name)
        }

    for field_name in ("device_type", "serial_number"):
        if field_name in columns:
            continue
        field = Device._meta.get_field(field_name)
        schema_editor.add_field(Device, field)
        columns.add(field_name)

    # Historical rows predate the device-type field; treat them as phones until
    # an operator explicitly classifies them otherwise.
    Device.objects.filter(device_type="").update(device_type="گوشی")


class Migration(migrations.Migration):
    dependencies = [("devices", "0025_device_serial_number")]

    operations = [
        migrations.RunPython(repair_missing_device_columns, migrations.RunPython.noop),
    ]
