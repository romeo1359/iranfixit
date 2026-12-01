from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0121_sms_multi_device_acceptance_event")]

    operations = [
        migrations.AddField(
            model_name="partseller",
            name="default_warranty_days",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="partseller",
            name="warranty_terms",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="partoffer",
            name="warranty_terms",
            field=models.TextField(blank=True),
        ),
    ]
