from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("devices", "0018_imeireport_validity_and_consent"), ("repairs", "0085_inventorymovement_purchase_snapshot")]
    operations = [
        migrations.AddField(model_name="theftreportpayment", name="purpose", field=models.CharField(choices=[("registration", "ثبت گزارش سرقت"), ("renewal", "تمدید هشدار سرقت")], db_index=True, default="registration", max_length=20)),
        migrations.AddField(model_name="theftreportpayment", name="renewal_months", field=models.PositiveSmallIntegerField(default=0)),
        migrations.AddField(model_name="theftreportpayment", name="renewal_report", field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="renewal_payments", to="devices.imeireport")),
    ]
