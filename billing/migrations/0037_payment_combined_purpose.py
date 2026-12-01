from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billing", "0036_financialtransaction_is_immutable")]

    operations = [
        migrations.AlterField(
            model_name="paymenttransaction",
            name="purpose",
            field=models.CharField(
                choices=[
                    ("invoice", "پرداخت فاکتور تعمیر"),
                    ("pickup_fee", "پرداخت کرایه پیک"),
                    ("invoice_and_pickup", "پرداخت فاکتور و کرایه پیک"),
                ],
                max_length=20,
            ),
        ),
    ]
