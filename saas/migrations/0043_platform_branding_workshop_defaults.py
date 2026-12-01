from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0042_platform_tax_and_invoice_breakdown"),
    ]

    operations = [
        migrations.AddField(
            model_name="platformbrandingsetting",
            name="default_workshop_cover",
            field=models.ImageField(
                blank=True,
                upload_to="platform/branding/workshop-defaults/",
            ),
        ),
        migrations.AddField(
            model_name="platformbrandingsetting",
            name="default_workshop_logo",
            field=models.ImageField(
                blank=True,
                upload_to="platform/branding/workshop-defaults/",
            ),
        ),
    ]
