from django.db import migrations, models
class Migration(migrations.Migration):
    dependencies=[('billing','0020_unique_open_personal_payment')]
    operations=[migrations.AddField(model_name='financialtransaction',name='settlement_group',field=models.UUIDField(blank=True,db_index=True,help_text='گروه تسویه چندروشی یک رویداد',null=True))]
