import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0066_device_type_catalog_defaults"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="TheftRewardEscrow",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("tenant_schema", models.CharField(blank=True, db_index=True, max_length=63)),
                ("report_id", models.PositiveBigIntegerField(db_index=True)),
                ("report_tracking_code", models.CharField(blank=True, db_index=True, max_length=24)),
                ("imei", models.CharField(db_index=True, max_length=15)),
                ("owner_payment_public_id", models.CharField(blank=True, db_index=True, max_length=64)),
                ("reward_amount_toman", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("status", models.CharField(choices=[("funded", "وجه نزد پلتفرم"), ("claimed", "درخواست یابنده"), ("approved", "تأیید پرداخت جایزه"), ("paid", "پرداخت‌شده به یابنده"), ("refunded", "عودت‌شده به مالک"), ("cancelled", "لغوشده")], db_index=True, default="funded", max_length=20)),
                ("finder_sighting_id", models.PositiveBigIntegerField(blank=True, db_index=True, null=True)),
                ("finder_name", models.CharField(blank=True, max_length=180)),
                ("finder_phone", models.CharField(blank=True, db_index=True, max_length=20)),
                ("payout_method", models.CharField(blank=True, choices=[("card", "کارت بانکی"), ("iban", "شماره شبا")], max_length=20)),
                ("payout_account_secret", models.TextField(blank=True)),
                ("payout_account_hint", models.CharField(blank=True, max_length=80)),
                ("claim_note", models.TextField(blank=True)),
                ("claimed_at", models.DateTimeField(blank=True, null=True)),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("payout_reference", models.CharField(blank=True, max_length=180)),
                ("paid_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("approved_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="approved_theft_rewards", to=settings.AUTH_USER_MODEL)),
                ("organization", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="theft_reward_escrows", to="saas.organization")),
            ],
            options={"ordering": ["-created_at"], "verbose_name": "وجه جایزه گوشی سرقتی", "verbose_name_plural": "وجوه جایزه گوشی‌های سرقتی"},
        ),
        migrations.AddConstraint(model_name="theftrewardescrow", constraint=models.UniqueConstraint(fields=("tenant_schema", "report_id"), name="saas_theft_reward_report_unique")),
        migrations.AddIndex(model_name="theftrewardescrow", index=models.Index(fields=["status", "created_at"], name="saas_theft_reward_status")),
        migrations.AddIndex(model_name="theftrewardescrow", index=models.Index(fields=["imei", "status"], name="saas_theft_reward_imei")),
    ]
