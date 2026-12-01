from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("repairs", "0070_marketplace_auction_expansion")]
    operations = [
        migrations.AlterField(
            model_name="inventorymovement",
            name="kind",
            field=models.CharField(choices=[("in", "خرید قطعه"), ("out", "فروش قطعه"), ("use", "مصرف برای تعمیر"), ("return", "برگشت به انبار"), ("adjust", "اصلاح موجودی")], max_length=20),
        ),
    ]
