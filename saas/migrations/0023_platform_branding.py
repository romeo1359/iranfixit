from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0022_supportticket_supportticketmessage_and_more")]

    operations = [
        migrations.CreateModel(
            name="PlatformBrandingSetting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("favicon", models.ImageField(blank=True, upload_to="platform/branding/favicon/")),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "هویت بصری پلتفرم",
                "verbose_name_plural": "تنظیمات هویت بصری پلتفرم",
            },
        ),
        migrations.AlterField(
            model_name="platformauditlog",
            name="action",
            field=models.CharField(
                choices=[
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
                    ("plan_upgraded", "ارتقای پلن"),
                    ("platform_settings_updated", "ویرایش تنظیمات پلتفرم"),
                ],
                max_length=40,
            ),
        ),
    ]
