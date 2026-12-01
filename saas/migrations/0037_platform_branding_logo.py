from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0036_platform_help_setting")]
    operations = [
        migrations.AddField(
            model_name="platformbrandingsetting",
            name="logo",
            field=models.ImageField(blank=True, upload_to="platform/branding/logo/"),
        ),
    ]
