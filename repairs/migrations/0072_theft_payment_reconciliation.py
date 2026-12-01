from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0071_inventory_sms_labels"),
    ]

    operations = [
        migrations.AddField(
            model_name="theftreportpayment",
            name="notification_error",
            field=models.CharField(blank=True, max_length=500),
        ),
        migrations.AddField(
            model_name="theftreportpayment",
            name="notification_claimed_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="theftreportpayment",
            name="notification_sent_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="theftreportpayment",
            name="callback_attempts",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="theftreportpayment",
            name="last_callback_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="theftreportpayment",
            name="reconciliation_required",
            field=models.BooleanField(db_index=True, default=False),
        ),
    ]
