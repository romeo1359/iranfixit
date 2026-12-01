from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("saas", "0016_organization_sms_credit_balance_toman_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="PlatformAdvertisementClick",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("target", models.CharField(blank=True, db_index=True, max_length=20)),
                ("display_page", models.CharField(blank=True, db_index=True, max_length=20)),
                ("province", models.CharField(blank=True, db_index=True, max_length=120)),
                ("city", models.CharField(blank=True, db_index=True, max_length=120)),
                ("hour", models.PositiveSmallIntegerField(db_index=True, default=0)),
                ("daypart", models.CharField(choices=[("morning", "صبح"), ("afternoon", "ظهر"), ("evening", "عصر"), ("night", "شب")], db_index=True, default="morning", max_length=20)),
                ("url", models.CharField(blank=True, max_length=300)),
                ("ip_address", models.GenericIPAddressField(blank=True, null=True)),
                ("user_agent", models.CharField(blank=True, max_length=300)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("advertisement", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="clicks", to="saas.platformadvertisement")),
                ("organization", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="platform_ad_clicks", to="saas.organization")),
                ("user", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="platform_ad_clicks", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "کلیک تبلیغ",
                "verbose_name_plural": "کلیک‌های تبلیغات",
                "ordering": ["-created_at"],
            },
        ),
    ]
