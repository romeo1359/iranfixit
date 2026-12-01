from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies=[("saas","0041_auction_valuation_quality_score")]
    operations=[
      migrations.CreateModel(name="PlatformTaxSetting",fields=[("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),("is_enabled",models.BooleanField(default=True)),("charge_tax_percent",models.DecimalField(decimal_places=2,default=10,max_digits=5)),("title",models.CharField(default="مالیات و عوارض خدمات پلتفرم",max_length=120)),("updated_at",models.DateTimeField(auto_now=True))],options={"verbose_name":"تنظیم مالیات پلتفرم","verbose_name_plural":"تنظیمات مالیات پلتفرم"}),
      migrations.AddField(model_name="saaspurchaseinvoice",name="subtotal_toman",field=models.DecimalField(decimal_places=2,default=0,max_digits=14)),
      migrations.AddField(model_name="saaspurchaseinvoice",name="tax_percent",field=models.DecimalField(decimal_places=2,default=0,max_digits=5)),
      migrations.AddField(model_name="saaspurchaseinvoice",name="tax_amount_toman",field=models.DecimalField(decimal_places=2,default=0,max_digits=14)),
      migrations.RunSQL("UPDATE saas_saaspurchaseinvoice SET subtotal_toman = amount_toman WHERE subtotal_toman = 0 AND amount_toman <> 0", migrations.RunSQL.noop),
    ]
