from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("technicians", "0006_owner_employment_type")]
    operations = [
        migrations.AddField(model_name="technician", name="province", field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name="technician", name="city", field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name="technician", name="latitude", field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
        migrations.AddField(model_name="technician", name="longitude", field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
    ]
