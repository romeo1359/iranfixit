from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("customers", "0009_customer_needs_review_allow_empty_legacy_phone")]
    operations = [
        migrations.AddField(model_name="customer", name="province", field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name="customer", name="city", field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name="customer", name="latitude", field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
        migrations.AddField(model_name="customer", name="longitude", field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
    ]
