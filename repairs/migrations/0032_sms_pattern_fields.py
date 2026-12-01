from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("repairs", "0031_smsprovidersetting_api_base_url_and_more")]
    operations = [
        migrations.AddField(model_name="repairnotification", name="send_mode", field=models.CharField(choices=[("text", "متن عادی"), ("pattern", "پترن خدماتی")], default="text", max_length=20)),
        migrations.AddField(model_name="repairnotification", name="pattern_code", field=models.CharField(blank=True, max_length=120)),
        migrations.AddField(model_name="repairnotification", name="pattern_params", field=models.JSONField(blank=True, default=dict)),
        migrations.AddField(model_name="smstemplate", name="send_mode", field=models.CharField(choices=[("text", "متن عادی"), ("pattern", "پترن خدماتی")], default="text", max_length=20)),
        migrations.AddField(model_name="smstemplate", name="pattern_code", field=models.CharField(blank=True, help_text="کد پترن/Body ID پنل پیامک", max_length=120)),
        migrations.AddField(model_name="smstemplate", name="pattern_variables", field=models.CharField(blank=True, help_text="نام متغیرها به ترتیب، با ویرگول؛ مثل customer_name,repair_code", max_length=300)),
    ]
