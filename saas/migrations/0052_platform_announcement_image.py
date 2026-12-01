from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0051_platform_imei_provider_setting")]

    operations = [
        migrations.AddField(
            model_name="platformannouncement",
            name="image",
            field=models.ImageField(blank=True, upload_to="platform/announcements/%Y/%m/"),
        ),
    ]
