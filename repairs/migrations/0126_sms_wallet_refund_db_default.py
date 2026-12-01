from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0125_sms_wallet_refund_tracking")]

    operations = [
        migrations.AlterField(
            model_name="repairnotification",
            name="wallet_refunded_toman",
            field=models.DecimalField(
                decimal_places=2,
                default=0,
                db_default=0,
                max_digits=12,
            ),
        ),
    ]
