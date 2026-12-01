from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("devices", "0009_collect_existing_tac_for_review"),
    ]

    operations = [
        migrations.AddField(
            model_name="imeireport",
            name="reporter_name",
            field=models.CharField(blank=True, max_length=160),
        ),
        migrations.AddField(
            model_name="imeireport",
            name="reporter_phone",
            field=models.CharField(blank=True, db_index=True, max_length=20),
        ),
        migrations.AddField(
            model_name="imeireport",
            name="national_code",
            field=models.CharField(blank=True, db_index=True, max_length=10),
        ),
        migrations.AddField(
            model_name="imeireport",
            name="device_brand",
            field=models.CharField(blank=True, max_length=100),
        ),
        migrations.AddField(
            model_name="imeireport",
            name="device_model",
            field=models.CharField(blank=True, max_length=180),
        ),
        migrations.AddField(
            model_name="imeireport",
            name="lookup_source",
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.AddField(
            model_name="imeireport",
            name="is_device_verified",
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AddField(
            model_name="imeireport",
            name="location_address",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="imeireport",
            name="latitude",
            field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name="imeireport",
            name="longitude",
            field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name="imeireport",
            name="otp_verified_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name="imeireport",
            index=models.Index(fields=["imei", "is_active"], name="devices_ime_imei_148366_idx"),
        ),
        migrations.AddIndex(
            model_name="imeireport",
            index=models.Index(fields=["reporter_phone", "national_code"], name="devices_ime_reporte_fb5c73_idx"),
        ),
    ]
