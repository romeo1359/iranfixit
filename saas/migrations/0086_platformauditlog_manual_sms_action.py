from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0085_workshopoutsourcejob_source_issue_cost_ids"),
    ]

    operations = [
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
                    ("manual_sms_sent", "ارسال پیامک دستی به کاربر"),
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
                ],
                max_length=40,
            ),
        ),
    ]
