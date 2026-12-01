import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0088_organizationmembership_phone_key"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="MobileApiSession",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("device_id", models.CharField(db_index=True, max_length=100)),
                ("device_name", models.CharField(blank=True, max_length=120)),
                ("password_fingerprint", models.CharField(max_length=64)),
                ("access_token_hash", models.CharField(max_length=64, unique=True)),
                ("refresh_token_hash", models.CharField(max_length=64, unique=True)),
                ("previous_refresh_token_hash", models.CharField(blank=True, max_length=64, null=True, unique=True)),
                ("access_expires_at", models.DateTimeField(db_index=True)),
                ("refresh_expires_at", models.DateTimeField(db_index=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("last_used_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("revoked_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="mobile_api_sessions",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "نشست اپلیکیشن موبایل",
                "verbose_name_plural": "نشست‌های اپلیکیشن موبایل",
                "ordering": ["-created_at"],
                "indexes": [models.Index(fields=["user", "revoked_at"], name="saas_mobile_user_rev_idx")],
            },
        ),
    ]
