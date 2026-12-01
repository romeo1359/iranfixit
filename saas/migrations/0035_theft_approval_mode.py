from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies=[('saas','0034_theft_report_setting')]
    operations=[
        migrations.AddField(model_name='theftreportsetting',name='approval_mode',field=models.CharField(choices=[('automatic','تأیید خودکار پس از پرداخت'),('manual','تأیید دستی سوپرادمین')],db_index=True,default='manual',max_length=20)),
        migrations.AddField(model_name='theftreportsetting',name='public_cta_enabled',field=models.BooleanField(default=True)),
    ]
