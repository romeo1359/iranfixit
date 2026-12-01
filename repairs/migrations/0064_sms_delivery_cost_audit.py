from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0063_partrequest_master_catalog")]

    operations = [
        migrations.AlterField(
            model_name="repairnotification",
            name="delivery_status",
            field=models.CharField(
                choices=[
                    ("queued", "در صف ارسال"),
                    ("submitted", "تحویل‌شده به سرویس / در انتظار نتیجه"),
                    ("sent", "ارسال‌شده"),
                    ("failed", "ناموفق"),
                    ("manual_done", "پیگیری دستی انجام شد"),
                ],
                default="queued",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="repairnotification",
            name="provider_cost_toman",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=12),
        ),
        migrations.AddField(
            model_name="repairnotification",
            name="wallet_charged_toman",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=12),
        ),
        migrations.AddField(
            model_name="repairnotification",
            name="provider_balance_before",
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=20, null=True),
        ),
        migrations.AddField(
            model_name="repairnotification",
            name="provider_balance_after",
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=20, null=True),
        ),
        migrations.AddField(
            model_name="repairnotification",
            name="provider_balance_unit",
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.AddField(
            model_name="repairnotification",
            name="provider_status_checked_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="repairnotification",
            name="wallet_charged_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
