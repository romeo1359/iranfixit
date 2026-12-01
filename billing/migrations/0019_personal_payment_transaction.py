import uuid
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("billing", "0018_fiscal_open_constraint")]
    operations = [
        migrations.CreateModel(
            name="PersonalPaymentTransaction",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("organization", models.ForeignKey(blank=True, db_index=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="billing_personalpaymenttransaction_records", to="saas.organization")),
                ("public_id", models.UUIDField(db_index=True, default=uuid.uuid4, editable=False, unique=True)),
                ("link_public_id", models.UUIDField(db_index=True)),
                ("customer_name", models.CharField(max_length=180)),
                ("customer_phone", models.CharField(db_index=True, max_length=20)),
                ("gateway_code", models.CharField(max_length=20)),
                ("amount_toman", models.DecimalField(decimal_places=2, max_digits=14)),
                ("order_id", models.CharField(blank=True, max_length=32, unique=True)),
                ("status", models.CharField(choices=[("created", "ایجاد شده"), ("pending", "در انتظار نتیجه"), ("paid", "پرداخت موفق"), ("failed", "ناموفق"), ("canceled", "لغو شده"), ("expired", "منقضی شده")], db_index=True, default="created", max_length=20)),
                ("authority", models.CharField(blank=True, max_length=180)),
                ("token", models.CharField(blank=True, max_length=300)),
                ("reference_id", models.CharField(blank=True, max_length=180)),
                ("sale_reference_id", models.CharField(blank=True, max_length=180)),
                ("card_pan", models.CharField(blank=True, max_length=80)),
                ("request_payload", models.JSONField(blank=True, default=dict)),
                ("response_payload", models.JSONField(blank=True, default=dict)),
                ("callback_payload", models.JSONField(blank=True, default=dict)),
                ("failure_message", models.CharField(blank=True, max_length=500)),
                ("debt_before_toman", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("debt_after_toman", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("allocated_amount_toman", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("notification_message_id", models.CharField(blank=True, max_length=180)),
                ("notification_error", models.CharField(blank=True, max_length=500)),
                ("notification_sent_at", models.DateTimeField(blank=True, null=True)),
                ("paid_at", models.DateTimeField(blank=True, null=True)),
                ("verified_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("gateway_setting", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="personal_transactions", to="billing.paymentgatewaysetting")),
                ("party", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="personal_payment_transactions", to="billing.accountparty")),
            ],
            options={"verbose_name": "پرداخت شخصی بدهی", "verbose_name_plural": "پرداخت‌های شخصی بدهی", "ordering": ["-created_at"]},
        ),
        migrations.AddIndex(model_name="personalpaymenttransaction", index=models.Index(fields=["party", "status", "created_at"], name="billing_per_party_0be2c3_idx")),
        migrations.AddIndex(model_name="personalpaymenttransaction", index=models.Index(fields=["gateway_code", "created_at"], name="billing_per_gateway_e012e3_idx")),
    ]
