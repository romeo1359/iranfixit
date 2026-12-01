from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies=[('devices','0015_imei_theft_sighting'),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.AddField(model_name='imeireport',name='approval_status',field=models.CharField(choices=[('pending','در انتظار تأیید'),('approved','تأیید شده'),('rejected','رد شده')],db_index=True,default='approved',max_length=20)),
        migrations.AddField(model_name='imeireport',name='approved_by',field=models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,related_name='approved_imei_reports',to=settings.AUTH_USER_MODEL)),
        migrations.AddField(model_name='imeireport',name='approved_at',field=models.DateTimeField(blank=True,null=True)),
        migrations.AddField(model_name='imeireport',name='rejection_reason',field=models.TextField(blank=True)),
    ]
