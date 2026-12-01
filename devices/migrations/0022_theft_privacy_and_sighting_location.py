from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("devices", "0021_device_nullable_imei"),
    ]

    operations = [
        migrations.AddField(
            model_name="imeireport",
            name="workshop_contact_visible",
            field=models.BooleanField(
                db_index=True,
                default=False,
                help_text="فقط با رضایت مالک، نام و شماره تماس او در هشدار تعمیرگاه نمایش داده می‌شود.",
            ),
        ),
        migrations.AddField(
            model_name="imeitheftsighting",
            name="finder_phone",
            field=models.CharField(blank=True, db_index=True, max_length=20),
        ),
        migrations.AddField(
            model_name="imeitheftsighting",
            name="location_address",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="imeitheftsighting",
            name="latitude",
            field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name="imeitheftsighting",
            name="longitude",
            field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True),
        ),
    ]
