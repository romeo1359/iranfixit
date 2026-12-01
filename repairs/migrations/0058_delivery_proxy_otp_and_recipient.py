from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def seed_delivery_template(apps, schema_editor):
    SmsTemplate = apps.get_model("repairs", "SmsTemplate")
    values = {
        "title": "اعتبارسنجی تحویل به مراجعه‌کننده",
        "body": "%verification_code% کد تأیید تحویل قبض %repair_code% به %recipient_first_name% %recipient_last_name% است. این کد را فقط در صورت تأیید تحویل اعلام کنید.",
        "pattern_variables": "verification_code,repair_code,recipient_first_name,recipient_last_name",
        "send_mode": "text",
        "is_active": True,
        "send_automatically": False,
    }
    SmsTemplate.objects.update_or_create(organization_id=None, code="delivery_proxy_verification", defaults=values)


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0057_repairissuecost_assigned_by"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField(
            model_name="repair",
            name="delivery_recipient_type",
            field=models.CharField(choices=[("owner", "مالک دستگاه"), ("proxy", "مراجعه‌کننده معرفی‌شده")], default="owner", max_length=20),
        ),
        migrations.AddField(model_name="repair", name="delivery_recipient_first_name", field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name="repair", name="delivery_recipient_last_name", field=models.CharField(blank=True, max_length=100)),
        migrations.AddField(model_name="repair", name="delivery_owner_otp_verified_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            model_name="repair",
            name="delivery_verified_by",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="verified_repair_deliveries", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name="otpchallenge",
            name="context_data",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AlterField(
            model_name="otpchallenge",
            name="purpose",
            field=models.CharField(choices=[("register", "ثبت‌نام"), ("password_reset", "بازیابی رمز عبور"), ("theft_report", "تأیید گزارش سرقت"), ("delivery_proxy", "تأیید تحویل به مراجعه‌کننده")], db_index=True, max_length=30),
        ),
        migrations.AlterField(
            model_name="smstemplate",
            name="code",
            field=models.CharField(choices=[("otp_registration", "ثبت‌نام و اعتبارسنجی موبایل"), ("password_reset_code", "کد فراموشی رمز ورود"), ("theft_report_verification", "اعتبارسنجی ثبت گزارش سرقت"), ("delivery_proxy_verification", "اعتبارسنجی تحویل به مراجعه‌کننده"), ("theft_report_tracking", "لینک پیگیری گزارش سرقت"), ("repair_received", "پذیرش جدید"), ("repair_success_ready", "تعمیر موفق و آماده تحویل"), ("repair_failed_ready", "تعمیر ناموفق و آماده تحویل"), ("repair_failed_auction", "تعمیر ناموفق و شرکت در مزایده"), ("payment_success", "پرداخت موفق"), ("check_due", "سررسید چک"), ("check_returned", "اطلاع چک برگشتی"), ("ready_customer", "آماده تحویل"), ("waiting_part_customer", "منتظر قطعه"), ("delivered_warranty", "تحویل و گارانتی"), ("warranty_expiring", "یادآوری پایان گارانتی"), ("debt_reminder", "یادآوری بدهی"), ("custom", "متن دستی")], max_length=80),
        ),
        migrations.RunPython(seed_delivery_template, migrations.RunPython.noop),
    ]
