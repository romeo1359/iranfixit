from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("devices", "0011_tacdeviceidentity_sample_imei")]

    operations = [
        migrations.AddField(
            model_name="imeireport",
            name="police_tracking_code",
            field=models.CharField(blank=True, db_index=True, max_length=80),
        ),
        migrations.AddField(
            model_name="imeireport",
            name="incident_at",
            field=models.CharField(blank=True, max_length=40),
        ),
    ]
