from django.db import migrations, models


TEMPLATES = {
    "otp_registration": ("ثبت‌نام و اعتبارسنجی موبایل", "{verification_code} کد ثبت‌نام و اعتبارسنجی موبایل شما در {site_name} است. اعتبار کد: {expires_minutes} دقیقه.", "verification_code,site_name,expires_minutes"),
    "password_reset_code": ("کد فراموشی رمز ورود", "{reset_code} کد بازیابی رمز ورود شما در {site_name} است. اعتبار کد: {expires_minutes} دقیقه.", "reset_code,site_name,expires_minutes"),
    "repair_received": ("پذیرش جدید", "{customer_name} عزیز، دستگاه {device} با شماره پذیرش {repair_code} در {workshop_name} ثبت شد. پیگیری: {online_link}", "customer_name,device,repair_code,workshop_name,online_link"),
    "repair_success_ready": ("تعمیر موفق و آماده تحویل", "{customer_name} عزیز، تعمیر دستگاه {device} با شماره پذیرش {repair_code} موفق بود و آماده تحویل است. مانده: {amount_due} تومان. {online_link}", "customer_name,device,repair_code,amount_due,online_link"),
    "repair_failed_ready": ("تعمیر ناموفق و آماده تحویل", "{customer_name} عزیز، تعمیر دستگاه {device} با شماره پذیرش {repair_code} انجام نشد و دستگاه آماده تحویل است. توضیح: {repair_result_note}. {online_link}", "customer_name,device,repair_code,repair_result_note,online_link"),
    "repair_failed_auction": ("تعمیر ناموفق و شرکت در مزایده", "{customer_name} عزیز، تعمیر دستگاه {device} با شماره پذیرش {repair_code} انجام نشد. برای ثبت دستگاه در مزایده از این لینک استفاده کنید: {auction_link}", "customer_name,device,repair_code,auction_link"),
    "payment_success": ("پرداخت موفق", "{customer_name} عزیز، پرداخت مبلغ {payment_amount} تومان با کد رهگیری {tracking_code} با موفقیت ثبت شد. شماره پذیرش: {repair_code}.", "customer_name,payment_amount,tracking_code,repair_code"),
    "check_due": ("سررسید چک", "یادآوری: چک شماره {check_number} به مبلغ {check_amount} تومان در تاریخ {check_due_date} سررسید می‌شود. صاحب چک: {check_owner}.", "check_number,check_amount,check_due_date,check_owner"),
    "check_returned": ("اطلاع چک برگشتی", "چک شماره {check_number} به مبلغ {check_amount} تومان برگشت خورده است. علت: {check_return_reason}. لطفاً با {workshop_name} تماس بگیرید.", "check_number,check_amount,check_return_reason,workshop_name"),
}


def seed_templates(apps, schema_editor):
    SmsTemplate = apps.get_model("repairs", "SmsTemplate")
    for code, (title, body, variables) in TEMPLATES.items():
        template, created = SmsTemplate.objects.get_or_create(
            organization_id=None,
            code=code,
            defaults={
                "title": title,
                "body": body,
                "pattern_variables": variables,
                "send_mode": "text",
                "is_active": True,
            },
        )
        if created:
            continue
        changed = []
        if not template.title:
            template.title = title
            changed.append("title")
        if not template.body:
            template.body = body
            changed.append("body")
        if not template.pattern_variables:
            template.pattern_variables = variables
            changed.append("pattern_variables")
        if changed:
            template.save(update_fields=changed)


class Migration(migrations.Migration):
    dependencies = [("repairs", "0051_smsprovidersetting_ticket_sms_on_close_and_more")]

    operations = [
        migrations.AlterField(
            model_name="smstemplate",
            name="code",
            field=models.CharField(
                choices=[
                    ("otp_registration", "ثبت‌نام و اعتبارسنجی موبایل"),
                    ("password_reset_code", "کد فراموشی رمز ورود"),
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
        migrations.AlterField(
            model_name="smstemplate",
            name="body",
            field=models.TextField(help_text="متغیرهای مجاز از پنل سوپرادمین نمایش داده می‌شوند؛ مانند {customer_name}، {repair_code}، {verification_code} و {check_due_date}."),
        ),
        migrations.AlterField(
            model_name="workshopprofile",
            name="logo_image",
            field=models.ImageField(blank=True, upload_to="workshops/logos/"),
        ),
        migrations.AlterField(
            model_name="workshopprofile",
            name="cover_image",
            field=models.ImageField(blank=True, upload_to="workshops/covers/"),
        ),
        migrations.RunPython(seed_templates, migrations.RunPython.noop),
    ]
