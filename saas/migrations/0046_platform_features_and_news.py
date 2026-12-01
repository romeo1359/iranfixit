from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0045_platform_device_identity_banks"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PlatformFeatureSetting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("part_chat_enabled", models.BooleanField(default=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "امکانات سراسری پلتفرم",
                "verbose_name_plural": "تنظیمات امکانات سراسری پلتفرم",
            },
        ),
        migrations.CreateModel(
            name="PlatformNewsItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=180)),
                ("summary", models.TextField(max_length=900)),
                ("source_type", models.CharField(choices=[("manual", "ثبت دستی"), ("ai", "جست‌وجو و نگارش هوش مصنوعی")], db_index=True, default="manual", max_length=20)),
                ("source_name", models.CharField(blank=True, max_length=120)),
                ("source_url", models.URLField(blank=True)),
                ("ai_prompt", models.TextField(blank=True)),
                ("is_active", models.BooleanField(db_index=True, default=False)),
                ("is_pinned", models.BooleanField(db_index=True, default=False)),
                ("published_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("expires_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="platform_news_items", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "خبر داشبورد",
                "verbose_name_plural": "اخبار داشبورد",
                "ordering": ["-is_pinned", "-published_at", "-id"],
            },
        ),
    ]
