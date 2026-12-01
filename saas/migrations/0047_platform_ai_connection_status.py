from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0046_platform_features_and_news")]

    operations = [
        migrations.AddField(
            model_name="platformaisetting",
            name="last_connection_status",
            field=models.CharField(
                choices=[
                    ("unknown", "بررسی نشده"),
                    ("connected", "متصل است"),
                    ("failed", "اتصال ناموفق"),
                ],
                default="unknown",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="platformaisetting",
            name="last_connection_checked_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="platformaisetting",
            name="last_connection_error",
            field=models.CharField(blank=True, max_length=500),
        ),
    ]
