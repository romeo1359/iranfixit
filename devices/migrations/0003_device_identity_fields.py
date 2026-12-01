# Generated manually to keep devices models and migrations in sync.
#
# This migration is intentionally defensive because some previous local builds
# shipped a parallel devices.0003 migration.  Do not use the historical Device
# model inside the data migration for fields that are being added in the same
# migration; on Django 5 the historical state does not yet expose those fields.

from django.db import migrations, models


def _existing_columns(schema_editor, table):
    with schema_editor.connection.cursor() as cursor:
        return {c.name for c in schema_editor.connection.introspection.get_table_description(cursor, table)}


def add_device_identity_columns(apps, schema_editor):
    Device = apps.get_model("devices", "Device")
    table = Device._meta.db_table
    existing = _existing_columns(schema_editor, table)

    fields = []
    if "tac" not in existing:
        field = models.CharField(max_length=8, blank=True, default="", db_index=True)
        field.set_attributes_from_name("tac")
        fields.append(field)
    if "technical_model" not in existing:
        field = models.CharField(max_length=160, blank=True, default="")
        field.set_attributes_from_name("technical_model")
        fields.append(field)
    if "marketing_name" not in existing:
        field = models.CharField(max_length=160, blank=True, default="")
        field.set_attributes_from_name("marketing_name")
        fields.append(field)

    for field in fields:
        schema_editor.add_field(Device, field)


def backfill_device_identity(apps, schema_editor):
    """Backfill with raw SQL so this works before migration state exposes fields."""
    Device = apps.get_model("devices", "Device")
    table = Device._meta.db_table
    existing = _existing_columns(schema_editor, table)
    required = {"id", "imei", "model", "tac", "technical_model", "marketing_name"}
    if not required.issubset(existing):
        # Nothing fatal: old/partial DB states should not block migration graph.
        return

    qn = schema_editor.quote_name
    table_q = qn(table)
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            f"SELECT {qn('id')}, {qn('imei')}, {qn('model')}, {qn('tac')}, "
            f"{qn('technical_model')}, {qn('marketing_name')} FROM {table_q}"
        )
        rows = cursor.fetchall()
        for row in rows:
            device_id, imei, model, tac, technical_model, marketing_name = row
            imei_s = str(imei or "")
            model_s = str(model or "")
            new_tac = tac or ""
            if not new_tac and len(imei_s) >= 8 and imei_s != "000000000000000":
                new_tac = imei_s[:8]
            new_technical_model = technical_model or model_s
            new_marketing_name = marketing_name or model_s
            if new_tac != (tac or "") or new_technical_model != (technical_model or "") or new_marketing_name != (marketing_name or ""):
                cursor.execute(
                    f"UPDATE {table_q} SET {qn('tac')}=%s, {qn('technical_model')}=%s, {qn('marketing_name')}=%s "
                    f"WHERE {qn('id')}=%s",
                    [new_tac, new_technical_model, new_marketing_name, device_id],
                )


class Migration(migrations.Migration):

    dependencies = [
        ("devices", "0002_imeireport"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(add_device_identity_columns, migrations.RunPython.noop),
                migrations.RunPython(backfill_device_identity, migrations.RunPython.noop),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="device",
                    name="tac",
                    field=models.CharField(blank=True, db_index=True, default="", max_length=8),
                ),
                migrations.AddField(
                    model_name="device",
                    name="technical_model",
                    field=models.CharField(blank=True, default="", max_length=160),
                ),
                migrations.AddField(
                    model_name="device",
                    name="marketing_name",
                    field=models.CharField(blank=True, default="", max_length=160),
                ),
            ],
        ),
    ]
