from django.db import migrations, models


def backfill_device_type(apps, schema_editor):
    Device = apps.get_model("devices", "Device")
    Device.objects.filter(device_type="").update(device_type="گوشی")


class Migration(migrations.Migration):
    dependencies = [("devices", "0022_theft_privacy_and_sighting_location")]
    operations = [
        migrations.AddField(
            model_name="device",
            name="device_type",
            field=models.CharField(blank=True, db_index=True, default="", max_length=80),
        ),
        migrations.RunPython(backfill_device_type, migrations.RunPython.noop),
    ]
