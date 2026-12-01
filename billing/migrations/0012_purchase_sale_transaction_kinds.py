# Generated manually: add purchase/sale transaction kinds.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("billing", "0011_check_lifecycle_return_owner"),
    ]

    operations = [
        migrations.AlterField(
            model_name="financialtransaction",
            name="kind",
            field=models.CharField(choices=[
                ("receipt", "دریافت"),
                ("payment", "پرداخت"),
                ("expense", "هزینه"),
                ("petty_in", "شارژ تنخواه"),
                ("petty_out", "خرج از تنخواه"),
                ("party_debt", "بدهکار شدن طرف حساب"),
                ("purchase", "خرید قطعه"),
                ("sale", "فروش قطعه"),
            ], max_length=20),
        ),
    ]
