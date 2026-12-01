from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0043_platform_branding_workshop_defaults")]

    operations = [
        migrations.CreateModel(
            name="PlatformTrustBadge",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("badge_type", models.CharField(choices=[("enamad", "اینماد"), ("samandehi", "ساماندهی"), ("union", "اتحادیه کسب‌وکارهای مجازی"), ("ssl", "گواهی امنیت"), ("custom", "نماد سفارشی")], default="custom", max_length=20)),
                ("title", models.CharField(max_length=120)),
                ("image", models.ImageField(blank=True, upload_to="platform/branding/trust/")),
                ("image_url", models.URLField(blank=True)),
                ("target_url", models.URLField(blank=True)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("sort_order", models.PositiveSmallIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"verbose_name": "نماد اعتماد صفحه اصلی", "verbose_name_plural": "نمادهای اعتماد صفحه اصلی", "ordering": ["sort_order", "id"]},
        ),
    ]
