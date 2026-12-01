from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0069_workshop_outsource"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PlatformCardTransferSetting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("singleton", models.BooleanField(default=True, editable=False, unique=True)),
                ("is_active", models.BooleanField(default=False)),
                ("card_number", models.CharField(blank=True, max_length=19)),
                ("account_holder", models.CharField(blank=True, max_length=160)),
                ("bank_name", models.CharField(blank=True, max_length=80)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "تنظیم کارت به کارت SaaS",
                "verbose_name_plural": "تنظیمات کارت به کارت SaaS",
            },
        ),
        migrations.CreateModel(
            name="SaasCardTransferProof",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("amount_toman", models.DecimalField(decimal_places=2, help_text="مبلغ اعلام‌شده توسط کاربر", max_digits=14)),
                ("confirmed_amount_toman", models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                ("destination_card_number", models.CharField(max_length=19)),
                ("destination_account_holder", models.CharField(max_length=160)),
                ("transferred_at", models.DateTimeField()),
                ("reference_code", models.CharField(max_length=100, unique=True)),
                ("status", models.CharField(choices=[("submitted", "در انتظار بررسی"), ("approved", "تأیید شده"), ("rejected", "رد شده")], db_index=True, default="submitted", max_length=16)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("review_note", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("invoice", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="card_transfer_proof", to="saas.saaspurchaseinvoice")),
                ("reviewed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="reviewed_saas_card_transfer_proofs", to=settings.AUTH_USER_MODEL)),
                ("submitted_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="submitted_saas_card_transfer_proofs", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["-created_at"],
                "verbose_name": "رسید کارت به کارت SaaS",
                "verbose_name_plural": "رسیدهای کارت به کارت SaaS",
            },
        ),
        migrations.AlterField(
            model_name="platformauditlog",
            name="action",
            field=models.CharField(choices=[
                ("registration_approved", "تأیید ثبت‌نام"),
                ("registration_rejected", "رد ثبت‌نام"),
                ("organization_suspended", "تعلیق سازمان"),
                ("organization_activated", "فعال‌سازی سازمان"),
                ("staff_created", "ایجاد کاربر داخلی"),
                ("staff_status_changed", "تغییر وضعیت کاربر داخلی"),
                ("impersonation_started", "شروع ورود پشتیبانی"),
                ("impersonation_ended", "پایان ورود پشتیبانی"),
                ("password_reset", "بازنشانی رمز عبور"),
                ("password_changed", "تغییر رمز عبور"),
                ("module_purchased", "خرید ماژول"),
                ("advertisement_created", "ایجاد تبلیغ"),
                ("advertisement_updated", "ویرایش تبلیغ"),
                ("saas_invoice_created", "ایجاد فاکتور SaaS"),
                ("saas_invoice_manual_approved", "تأیید دستی فاکتور SaaS"),
                ("saas_card_transfer_submitted", "ثبت رسید کارت به کارت SaaS"),
                ("saas_card_transfer_reviewed", "بررسی رسید کارت به کارت SaaS"),
                ("plan_upgraded", "ارتقای پلن"),
                ("platform_settings_updated", "ویرایش تنظیمات پلتفرم"),
                ("theft_sighting_reported", "گزارش مشاهده گوشی سرقتی"),
                ("theft_report_settings_updated", "ویرایش تنظیمات گزارش سرقت"),
                ("theft_reward_approved", "تأیید جایزه گوشی سرقتی"),
                ("theft_reward_paid", "ثبت پرداخت جایزه گوشی سرقتی"),
                ("platform_features_updated", "ویرایش امکانات سراسری"),
                ("platform_news_updated", "مدیریت اخبار پلتفرم"),
            ], max_length=40),
        ),
    ]
