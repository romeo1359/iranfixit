from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billing", "0025_finalize_supplier_credit_purchase_index")]

    operations = [
        migrations.AddField(model_name="accountparty", name="credit_limit", field=models.DecimalField(decimal_places=2, default=0, max_digits=14)),
        migrations.AddField(model_name="accountparty", name="credit_score", field=models.PositiveSmallIntegerField(default=5, help_text="امتیاز اعتبار داخلی از ۱ تا ۱۰", validators=[MinValueValidator(1), MaxValueValidator(10)])),
        migrations.AddField(model_name="accountparty", name="debt_reminder_enabled", field=models.BooleanField(default=True)),
        migrations.AddField(model_name="accountparty", name="debt_reminder_interval_days", field=models.PositiveSmallIntegerField(default=7, validators=[MinValueValidator(2), MaxValueValidator(90)])),
        migrations.AddField(model_name="accountparty", name="last_debt_reminder_at", field=models.DateTimeField(blank=True, null=True)),
    ]
