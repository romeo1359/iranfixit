import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0032_technician_profile_image_review"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="PersonalPaymentLink",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.UUIDField(db_index=True, default=uuid.uuid4, editable=False, unique=True)),
                ("title", models.CharField(default="پرداخت آنلاین حساب", max_length=160)),
                ("gateway_code", models.CharField(blank=True, max_length=20)),
                ("minimum_amount_toman", models.DecimalField(decimal_places=2, default=10000, max_digits=14)),
                ("maximum_amount_toman", models.DecimalField(decimal_places=2, default=500000000, max_digits=14)),
                ("is_active", models.BooleanField(db_index=True, default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="created_personal_payment_links", to=settings.AUTH_USER_MODEL)),
                ("organization", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="personal_payment_link", to="saas.organization")),
            ],
            options={"verbose_name": "لینک پرداخت شخصی", "verbose_name_plural": "لینک‌های پرداخت شخصی", "ordering": ["organization_id"]},
        ),
    ]
