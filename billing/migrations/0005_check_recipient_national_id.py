# Generated for IranFixit check recipient national id

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("billing", "0004_invoice_payment_breakdown"),
    ]

    operations = [
        migrations.AddField(
            model_name="check",
            name="recipient_national_id",
            field=models.CharField(default="", max_length=20),
        ),
    ]
