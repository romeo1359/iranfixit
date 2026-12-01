from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0056_seed_mobile_accessory_parts"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PlatformSiteStatusSetting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("mode", models.CharField(choices=[("normal", "سایت فعال"), ("notice", "نمایش پیام مهم"), ("maintenance", "در دست ساخت / توقف دسترسی عمومی")], db_index=True, default="normal", max_length=20)),
                ("title", models.CharField(default="در حال بهبود ایران فیکس هستیم", max_length=180)),
                ("message", models.TextField(default="برای ارائه تجربه بهتر، بخشی از سامانه در حال به‌روزرسانی است. خیلی زود برمی‌گردیم.", max_length=2000)),
                ("action_label", models.CharField(blank=True, max_length=80)),
                ("action_url", models.CharField(blank=True, max_length=500)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="platform_site_status_updates", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "وضعیت دسترسی سایت",
                "verbose_name_plural": "تنظیمات وضعیت دسترسی سایت",
            },
        ),
    ]
