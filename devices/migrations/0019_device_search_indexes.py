from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("devices", "0018_imeireport_validity_and_consent")]
    operations = [
        migrations.AddIndex(model_name="device", index=models.Index(fields=["organization", "imei"], name="device_org_imei_idx")),
        migrations.AddIndex(model_name="device", index=models.Index(fields=["customer", "brand"], name="device_cust_brand_idx")),
    ]
