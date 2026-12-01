from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0050_business_ownership_integrity")]

    operations = [
        migrations.CreateModel(
            name="PlatformImeiProviderSetting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("provider", models.CharField(default="alpha_imeicheck", max_length=30)),
                ("api_key", models.CharField(blank=True, max_length=260)),
                (
                    "endpoint_url",
                    models.CharField(
                        default="https://alpha.imeicheck.com/api/free_with_key/modelBrandName?key={token}&imei={imei}&format=json",
                        max_length=500,
                    ),
                ),
                ("is_enabled", models.BooleanField(default=False)),
                ("timeout_seconds", models.PositiveSmallIntegerField(default=6)),
                (
                    "last_connection_status",
                    models.CharField(
                        choices=[("unknown", "بررسی نشده"), ("connected", "متصل است"), ("failed", "اتصال ناموفق")],
                        default="unknown",
                        max_length=20,
                    ),
                ),
                ("last_connection_checked_at", models.DateTimeField(blank=True, null=True)),
                ("last_connection_error", models.CharField(blank=True, max_length=500)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "تنظیم سرویس IMEI",
                "verbose_name_plural": "تنظیمات سرویس IMEI",
            },
        ),
    ]
