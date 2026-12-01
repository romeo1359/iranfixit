from django.db import migrations, models


def add_marketing_name_column_if_missing(apps, schema_editor):
    table = "repairs_onlinerepairlead"
    existing = {c.name for c in schema_editor.connection.introspection.get_table_description(schema_editor.connection.cursor(), table)}
    if "device_marketing_name" in existing:
        return
    Lead = apps.get_model("repairs", "OnlineRepairLead")
    field = models.CharField(max_length=160, blank=True, default="")
    field.set_attributes_from_name("device_marketing_name")
    schema_editor.add_field(Lead, field)


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0023_inventory_work_part_color"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(add_marketing_name_column_if_missing, migrations.RunPython.noop),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="onlinerepairlead",
                    name="device_marketing_name",
                    field=models.CharField(max_length=160, blank=True, default=""),
                ),
            ],
        ),
    ]
