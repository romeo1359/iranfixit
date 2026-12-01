from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("devices", "0024_imeireport_reward_amount")]
    operations = [
        migrations.AddField(
            model_name="device",
            name="serial_number",
            field=models.CharField(blank=True, db_index=True, default="", max_length=120),
        ),
        migrations.AddIndex(
            model_name="device",
            index=models.Index(fields=["organization", "serial_number"], name="device_org_serial_idx"),
        ),
    ]
