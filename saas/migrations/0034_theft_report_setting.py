from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0033_personal_payment_link")]
    operations = [
        migrations.CreateModel(
            name="TheftReportSetting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("is_enabled", models.BooleanField(default=True)),
                ("payment_required", models.BooleanField(default=True)),
                ("price_toman", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("service_title", models.CharField(default="ثبت گزارش سرقت IMEI", max_length=160)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"verbose_name": "تنظیم گزارش سرقت", "verbose_name_plural": "تنظیمات گزارش سرقت"},
        ),
        migrations.AlterField(
            model_name="platformauditlog",
            name="action",
            field=models.CharField(choices=[
                ("registration_approved", "تأیید ثبت‌نام"), ("registration_rejected", "رد ثبت‌نام"),
                ("organization_suspended", "تعلیق سازمان"), ("organization_activated", "فعال‌سازی سازمان"),
                ("staff_created", "ایجاد کاربر داخلی"), ("staff_status_changed", "تغییر وضعیت کاربر داخلی"),
                ("impersonation_started", "شروع ورود پشتیبانی"), ("impersonation_ended", "پایان ورود پشتیبانی"),
                ("password_reset", "بازنشانی رمز عبور"), ("password_changed", "تغییر رمز عبور"),
                ("module_purchased", "خرید ماژول"), ("advertisement_created", "ایجاد تبلیغ"),
                ("advertisement_updated", "ویرایش تبلیغ"), ("saas_invoice_created", "ایجاد فاکتور SaaS"),
                ("saas_invoice_manual_approved", "تأیید دستی فاکتور SaaS"), ("plan_upgraded", "ارتقای پلن"),
                ("platform_settings_updated", "ویرایش تنظیمات پلتفرم"),
                ("theft_sighting_reported", "گزارش مشاهده گوشی سرقتی"),
                ("theft_report_settings_updated", "ویرایش تنظیمات گزارش سرقت"),
            ], max_length=40),
        ),
    ]
