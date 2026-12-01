from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("devices", "0023_device_type")]
    operations = [
        migrations.AddField(
            model_name="imeireport",
            name="reward_amount_toman",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=14),
        ),
    ]
