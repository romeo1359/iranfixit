from django.db import migrations, models
import django.core.validators


def seed_delivery_account_template(apps, schema_editor):
    SmsTemplate = apps.get_model("repairs", "SmsTemplate")
    SmsTemplate.objects.update_or_create(
        organization_id=None,
        code="delivery_account_summary",
        defaults={
            "title": "خلاصه حساب هنگام تحویل",
            "body": "%customer_name% عزیز؛ حساب قبلی: %previous_balance% تومان، مبلغ قبض %repair_code%: %current_invoice_amount% تومان، جمع: %total_account_amount% تومان. %short_link%",
            "pattern_variables": "customer_name,previous_balance,repair_code,current_invoice_amount,total_account_amount,short_link",
            "send_mode": "text",
            "is_active": True,
            "send_automatically": True,
        },
    )


class Migration(migrations.Migration):
    dependencies = [("repairs", "0058_delivery_proxy_otp_and_recipient")]
    operations = [
        migrations.AddField(
            model_name="workshopprofile",
            name="license_start_date",
            field=models.CharField(blank=True, help_text="تاریخ شروع جواز کسب به شمسی؛ اختیاری", max_length=20),
        ),
        migrations.AlterField(
            model_name="workshopprofile",
            name="license_number",
            field=models.CharField(blank=True, max_length=40, validators=[django.core.validators.RegexValidator("^\\d{10}$", "شماره جواز باید دقیقاً ۱۰ رقم عددی باشد.")]),
        ),
        migrations.AlterField(
            model_name="smstemplate",
            name="code",
            field=models.CharField(choices=[
                ("otp_registration", "ثبت‌نام و اعتبارسنجی موبایل"),
                ("password_reset_code", "کد فراموشی رمز ورود"),
                ("theft_report_verification", "اعتبارسنجی ثبت گزارش سرقت"),
                ("delivery_proxy_verification", "اعتبارسنجی تحویل به مراجعه‌کننده"),
                ("theft_report_tracking", "لینک پیگیری گزارش سرقت"),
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
                ("delivery_account_summary", "خلاصه حساب هنگام تحویل"),
                ("warranty_expiring", "یادآوری پایان گارانتی"),
                ("debt_reminder", "یادآوری بدهی"),
                ("custom", "متن دستی"),
            ], max_length=80),
        ),
        migrations.RunPython(seed_delivery_account_template, migrations.RunPython.noop),
    ]
