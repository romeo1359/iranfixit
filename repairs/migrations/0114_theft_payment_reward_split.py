from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0113_courier_fee_policy_redesign")]
    operations = [
        migrations.AddField(
            model_name="theftreportpayment",
            name="service_amount_toman",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=14),
        ),
        migrations.AddField(
            model_name="theftreportpayment",
            name="reward_amount_toman",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=14),
        ),
    ]
