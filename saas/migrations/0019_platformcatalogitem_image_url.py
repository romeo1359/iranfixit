from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("saas", "0018_platformcatalogitem_device_type"),
    ]

    operations = [
        migrations.AddField(
            model_name="platformcatalogitem",
            name="image_url",
            field=models.URLField(blank=True),
        ),
    ]
