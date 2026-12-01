from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0108_workshopprofile_about_workshop")]
    operations = [
        migrations.AddField(model_name="personprofile", name="province", field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name="personprofile", name="city", field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name="personprofile", name="latitude", field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
        migrations.AddField(model_name="personprofile", name="longitude", field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
    ]
