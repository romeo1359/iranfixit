from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0082_partseller_organization_scope")]

    operations = [
        migrations.AlterField(
            model_name="customerrepairrequest",
            name="pickup_fee_payment_status",
            field=models.CharField(
                choices=[
                    ("not_required", "بدون نیاز به پرداخت"),
                    ("pending", "در انتظار پرداخت"),
                    ("postpaid", "پس‌پرداخت در فاکتور"),
                    ("paid", "پرداخت شده"),
                    ("failed", "ناموفق"),
                ],
                default="not_required",
                max_length=20,
            ),
        ),
    ]
