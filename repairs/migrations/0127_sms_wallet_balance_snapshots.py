from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0126_sms_wallet_refund_db_default"),
    ]

    operations = [
        migrations.AddField(
            model_name="repairnotification",
            name="wallet_balance_before_toman",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True),
        ),
        migrations.AddField(
            model_name="repairnotification",
            name="wallet_balance_after_toman",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True),
        ),
    ]
