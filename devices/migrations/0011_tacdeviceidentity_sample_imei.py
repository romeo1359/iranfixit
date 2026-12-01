# Generated for IranFixit v18.18.0

from django.db import migrations, models


def backfill_sample_imei(apps, schema_editor):
    Device = apps.get_model("devices", "Device")
    TacDeviceIdentity = apps.get_model("devices", "TacDeviceIdentity")
    for identity in TacDeviceIdentity.objects.all().iterator():
        sample = ""
        device = (
            Device.objects.filter(tac=identity.tac)
            .exclude(imei__isnull=True)
            .order_by("-id")
            .first()
        )
        if device:
            digits = "".join(ch for ch in str(device.imei or "") if ch.isdigit())
            if len(digits) >= 15:
                sample = digits[:15]
        if sample:
            identity.sample_imei = sample
            identity.save(update_fields=["sample_imei"])


class Migration(migrations.Migration):
    dependencies = [
        ("devices", "0010_theft_report_legal_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="tacdeviceidentity",
            name="sample_imei",
            field=models.CharField(blank=True, db_index=True, default="", max_length=15),
        ),
        migrations.RunPython(backfill_sample_imei, migrations.RunPython.noop),
    ]
