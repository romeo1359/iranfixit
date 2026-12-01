from django.db import migrations


def collect_existing_tac(apps, schema_editor):
    Device = apps.get_model("devices", "Device")
    TacDeviceIdentity = apps.get_model("devices", "TacDeviceIdentity")
    for device in Device.objects.exclude(imei__in=["", "000000000000000"]).iterator():
        imei = "".join(ch for ch in str(device.imei or "") if ch.isdigit())
        tac = (device.tac or imei[:8] or "")[:8]
        if len(tac) != 8:
            continue
        brand = (device.brand or "").strip()
        technical_model = (device.technical_model or device.model or "").strip()
        marketing_name = (device.marketing_name or device.model or "").strip()
        if not (brand or technical_model or marketing_name):
            continue
        obj = TacDeviceIdentity.objects.filter(tac=tac).first()
        if obj:
            continue
        TacDeviceIdentity.objects.create(
            tac=tac,
            brand=brand,
            technical_model=technical_model,
            marketing_name=marketing_name,
            source="pending_review",
            lookup_count=1,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("devices", "0008_tacdeviceidentity_pending_review"),
    ]

    operations = [migrations.RunPython(collect_existing_tac, migrations.RunPython.noop)]
