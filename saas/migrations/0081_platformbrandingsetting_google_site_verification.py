from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0080_alter_workshopoutsourcejob_target_schema_name"),
    ]

    operations = [
        migrations.AddField(
            model_name="platformbrandingsetting",
            name="google_site_verification",
            field=models.CharField(
                blank=True,
                help_text="فقط مقدار content کد تأیید Google Search Console",
                max_length=255,
            ),
        ),
    ]
