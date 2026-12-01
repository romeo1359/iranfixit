from django.db import migrations, models


UNAVAILABLE_IMEIS = ("", "000000000000000")


def normalize_unavailable_imeis(apps, schema_editor):
    Device = apps.get_model("devices", "Device")
    Device.objects.filter(imei__in=UNAVAILABLE_IMEIS).update(imei=None, tac="")


class Migration(migrations.Migration):
    dependencies = [("devices", "0020_device_canonical_model_key_and_more")]

    operations = [
        migrations.AlterField(
            model_name="device",
            name="imei",
            field=models.CharField(blank=True, max_length=50, null=True),
        ),
        migrations.RunPython(normalize_unavailable_imeis, migrations.RunPython.noop),
    ]
