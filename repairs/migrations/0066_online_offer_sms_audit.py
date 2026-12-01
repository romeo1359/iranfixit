from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0065_inventorypart_image")]

    operations = [
        migrations.AddField(
            model_name="onlinerepairoffer",
            name="customer_sms_requested",
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AddField(
            model_name="onlinerepairoffer",
            name="customer_sms_sent_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="onlinerepairoffer",
            name="customer_sms_message_id",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="onlinerepairoffer",
            name="customer_sms_cost_toman",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=12),
        ),
        migrations.AddField(
            model_name="onlinerepairoffer",
            name="customer_sms_error",
            field=models.CharField(blank=True, max_length=500),
        ),
    ]
