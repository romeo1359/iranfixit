from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billing", "0037_payment_combined_purpose")]

    operations = [
        migrations.AlterField(
            model_name="accountparty",
            name="kind",
            field=models.CharField(
                choices=[
                    ("customer", "مشتری"),
                    ("colleague", "همکار"),
                    ("internal_seller", "قطعه فروش داخلی"),
                    ("company", "شرکت"),
                ],
                default="customer",
                max_length=20,
            ),
        ),
    ]
