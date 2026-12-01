from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("customers", "0006_customer_organization_alter_customer_phone_and_more")]

    operations = [
        migrations.AddField(model_name="customer", name="credit_score", field=models.PositiveSmallIntegerField(default=5, help_text="امتیاز اعتبار داخلی از ۱ تا ۱۰", validators=[MinValueValidator(1), MaxValueValidator(10)])),
        migrations.AddField(model_name="customer", name="debt_reminder_enabled", field=models.BooleanField(default=True)),
        migrations.AddField(model_name="customer", name="debt_reminder_interval_days", field=models.PositiveSmallIntegerField(default=7, validators=[MinValueValidator(2), MaxValueValidator(90)])),
    ]
