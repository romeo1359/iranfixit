from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0109_personprofile_canonical_location")]
    operations = [
        migrations.AddField(model_name="partseller", name="latitude", field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
        migrations.AddField(model_name="partseller", name="longitude", field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
    ]
