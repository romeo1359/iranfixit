import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0062_accountprofile_signup_referral"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="CourierDeliveryMission",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("repair_id", models.PositiveBigIntegerField(db_index=True)),
                ("repair_code", models.CharField(db_index=True, max_length=40)),
                ("customer_name", models.CharField(blank=True, max_length=180)),
                ("customer_phone", models.CharField(blank=True, max_length=20)),
                ("destination_province", models.CharField(blank=True, max_length=80)),
                ("destination_city", models.CharField(blank=True, max_length=80)),
                ("destination_address", models.TextField(blank=True)),
                ("destination_latitude", models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
                ("destination_longitude", models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
                ("repair_amount_toman", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("courier_fee_toman", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("total_paid_toman", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("payment_status", models.CharField(choices=[("pending", "در انتظار پرداخت"), ("paid", "پرداخت شده"), ("failed", "ناموفق")], db_index=True, default="pending", max_length=20)),
                ("payment_reference", models.CharField(blank=True, max_length=180)),
                ("status", models.CharField(choices=[("payment_pending", "در انتظار پرداخت مشتری"), ("available", "آماده پذیرش پیک"), ("accepted", "پذیرفته‌شده توسط پیک"), ("picked_up", "تحویل از تعمیرگاه به پیک"), ("delivered", "تحویل به مشتری"), ("cancelled", "لغوشده")], db_index=True, default="payment_pending", max_length=24)),
                ("terms_accepted_at", models.DateTimeField(blank=True, null=True)),
                ("paid_at", models.DateTimeField(blank=True, null=True)),
                ("accepted_at", models.DateTimeField(blank=True, null=True)),
                ("picked_up_at", models.DateTimeField(blank=True, null=True)),
                ("delivered_at", models.DateTimeField(blank=True, null=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("assigned_courier", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="courier_delivery_missions", to=settings.AUTH_USER_MODEL)),
                ("workshop", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="courier_delivery_missions", to="saas.organization")),
            ],
            options={
                "verbose_name": "مأموریت تحویل پیک",
                "verbose_name_plural": "مأموریت‌های تحویل پیک",
                "ordering": ["-updated_at", "-id"],
            },
        ),
        migrations.AddConstraint(
            model_name="courierdeliverymission",
            constraint=models.UniqueConstraint(fields=("workshop", "repair_id"), name="saas_unique_delivery_mission_repair"),
        ),
        migrations.AddIndex(model_name="courierdeliverymission", index=models.Index(fields=["status", "payment_status"], name="saas_courier_status_idx")),
        migrations.AddIndex(model_name="courierdeliverymission", index=models.Index(fields=["assigned_courier", "status"], name="saas_courier_user_idx")),
    ]
