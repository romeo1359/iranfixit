from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0124_auction_operational_policy")]

    operations = [
        migrations.AddField(
            model_name="repairnotification",
            name="wallet_refunded_toman",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=12),
        ),
        migrations.AddField(
            model_name="repairnotification",
            name="wallet_refunded_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
