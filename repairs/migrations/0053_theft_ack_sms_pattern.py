from django.db import migrations, models
import django.db.models.deletion


def seed_theft_pattern(apps, schema_editor):
    SmsTemplate = apps.get_model("repairs", "SmsTemplate")
    SmsTemplate.objects.get_or_create(
        code="theft_report_verification",
        defaults={
            "title": "اعتبارسنجی ثبت گزارش سرقت",
            "body": "{verification_code} کد تایید شماره موبایل برای ثبت گزارش سرقت در {site_name} است. اعتبار کد: {expires_minutes} دقیقه.",
            "pattern_variables": "verification_code,site_name,expires_minutes",
            "is_active": True,
        },
    )


class Migration(migrations.Migration):
    dependencies = [
        ("devices", "0012_imeireport_incident_fields"),
        ("repairs", "0052_sms_patterns_and_workshop_images"),
    ]

    operations = [
        migrations.AddField(
            model_name="repair",
            name="theft_alert_acknowledged",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="repair",
            name="theft_alert_acknowledged_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="repair",
            name="theft_alert_report",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="acknowledged_repairs", to="devices.imeireport"),
        ),
        migrations.AlterField(
            model_name="smstemplate",
            name="code",
            field=models.CharField(
                choices=[
                    ("otp_registration", "ثبت‌نام و اعتبارسنجی موبایل"),
                    ("password_reset_code", "کد فراموشی رمز ورود"),
                    ("theft_report_verification", "اعتبارسنجی ثبت گزارش سرقت"),
                    ("repair_received", "پذیرش جدید"),
                    ("repair_success_ready", "تعمیر موفق و آماده تحویل"),
                    ("repair_failed_ready", "تعمیر ناموفق و آماده تحویل"),
                    ("repair_failed_auction", "تعمیر ناموفق و شرکت در مزایده"),
                    ("payment_success", "پرداخت موفق"),
                    ("check_due", "سررسید چک"),
                    ("check_returned", "اطلاع چک برگشتی"),
                    ("ready_customer", "آماده تحویل"),
                    ("waiting_part_customer", "منتظر قطعه"),
                    ("delivered_warranty", "تحویل و گارانتی"),
                    ("warranty_expiring", "یادآوری پایان گارانتی"),
                    ("debt_reminder", "یادآوری بدهی"),
                    ("custom", "متن دستی"),
                ],
                max_length=80,
            ),
        ),
        migrations.RunPython(seed_theft_pattern, migrations.RunPython.noop),
    ]
