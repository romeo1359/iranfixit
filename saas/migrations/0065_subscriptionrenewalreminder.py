from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0064_platformhomehero"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="SubscriptionRenewalReminder",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source_type", models.CharField(choices=[("subscription", "اشتراک پنل"), ("module", "ماژول زمان‌دار")], db_index=True, max_length=20)),
                ("source_id", models.CharField(db_index=True, max_length=80)),
                ("source_label", models.CharField(max_length=180)),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("fingerprint", models.CharField(max_length=180, unique=True)),
                ("phone", models.CharField(blank=True, max_length=20)),
                ("message", models.CharField(max_length=500)),
                ("status", models.CharField(choices=[("pending", "در انتظار"), ("sent", "ارسال شد"), ("skipped", "بدون شماره"), ("failed", "ناموفق")], db_index=True, default="pending", max_length=20)),
                ("provider_message_id", models.CharField(blank=True, max_length=160)),
                ("error", models.CharField(blank=True, max_length=500)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="renewal_reminders", to="saas.organization")),
                ("owner", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="subscription_renewal_reminders", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "یادآوری تمدید",
                "verbose_name_plural": "یادآوری‌های تمدید",
                "ordering": ["-created_at"],
            },
        ),
        migrations.AddIndex(
            model_name="subscriptionrenewalreminder",
            index=models.Index(fields=["organization", "status", "expires_at"], name="saas_renew_org_status_idx"),
        ),
    ]
