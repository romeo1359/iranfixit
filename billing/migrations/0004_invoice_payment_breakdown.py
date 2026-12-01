# Generated for delivery payment breakdown

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("billing", "0003_accountparty_bankaccount_expensecategory_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="invoice",
            name="discount_amount",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=10),
        ),
        migrations.AddField(
            model_name="invoice",
            name="deposit_amount",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=10),
        ),
        migrations.AddField(
            model_name="invoice",
            name="paid_amount",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=10),
        ),
        migrations.AddField(
            model_name="invoice",
            name="credit_amount",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=10),
        ),
    ]
