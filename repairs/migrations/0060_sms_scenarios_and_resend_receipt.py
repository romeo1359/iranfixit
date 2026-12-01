from django.db import migrations, models


CHOICES = [
    ("otp_registration", "اعتبارسنجی ثبت‌نام ۴ رقمی"),
    ("password_reset_code", "اعتبارسنجی فراموشی رمز ۶ رقمی"),
    ("online_repair_verification", "اعتبارسنجی تعمیرات آنلاین"),
    ("theft_report_registered", "ثبت گزارش سرقت"),
    ("theft_report_verification", "اعتبارسنجی سرقت ۵ رقمی"),
    ("delivery_proxy_verification", "اعتبارسنجی تحویل به غیر"),
    ("theft_report_tracking", "لینک پیگیری گزارش سرقت"),
    ("repair_received", "پذیرش جدید"),
    ("repair_success_ready", "تعمیر موفق و آماده تحویل"),
    ("repair_failed_ready", "تعمیر ناموفق و آماده تحویل"),
    ("repair_no_action_ready", "بدون اقدام و آماده تحویل"),
    ("repair_coordination", "هماهنگی برای ادامه تعمیر"),
    ("repair_failed_auction", "دعوت تعمیر ناموفق به مزایده"),
    ("waiting_part_customer", "اعلان وضعیت درخواست قطعه"),
    ("delivery_customer_with_amount", "تحویل به مشتری با مبلغ"),
    ("delivery_customer_without_amount", "تحویل به مشتری بدون مبلغ"),
    ("delivery_colleague_with_amount", "تحویل به همکار با قیمت"),
    ("courier_request", "درخواست پیک"),
    ("courier_handoff_workshop", "تحویل از تعمیرگاه به پیک"),
    ("courier_pickup_customer", "دریافت دستگاه مشتری توسط پیک"),
    ("payment_success", "پرداخت موفق"),
    ("check_due", "سررسید چک"),
    ("check_returned", "اطلاع چک برگشتی"),
    ("ready_customer", "آماده تحویل"),
    ("delivered_warranty", "تحویل و گارانتی"),
    ("delivery_account_summary", "خلاصه حساب هنگام تحویل"),
    ("warranty_expiring", "یادآوری پایان گارانتی"),
    ("debt_reminder", "اعلان بدهی خودکار"),
    ("subscription_expiring", "نزدیک‌شدن پایان دوره پنل یا ماژول"),
    ("custom", "متن دستی"),
]

NOTIFICATION_CHOICES = [
    ("ready_customer", "اعلان آماده تحویل به مشتری"),
    ("waiting_part_customer", "اعلان وضعیت درخواست قطعه"),
    ("waiting_part_supplier", "اعلان تامین قطعه در پنل فروشندگان"),
    ("part_offer_received", "پیشنهاد قیمت قطعه"),
    ("part_offer_accepted", "پذیرش پیشنهاد قطعه"),
    ("waiting_coordination_customer", "هماهنگی با مشتری برای تعمیر"),
    ("customer_paid", "پرداخت مشتری"),
    ("courier_requested", "درخواست پیک"),
    ("discount_used", "استفاده از کد تخفیف"),
    ("pay_on_delivery", "نسیه یا پرداخت در محل"),
    ("courier_dispatched", "اعلام حرکت پیک"),
    ("pickup_fee_pending", "در انتظار پرداخت کرایه پیک"),
    ("pickup_fee_paid", "پرداخت کرایه پیک"),
    ("online_request_verified", "اعتبارسنجی تعمیرات آنلاین"),
    ("repair_received_sms", "ارسال مجدد قبض"),
    ("repair_success_ready", "تعمیر موفق و آماده تحویل"),
    ("repair_failed_ready", "تعمیر ناموفق و آماده تحویل"),
    ("repair_no_action_ready", "بدون اقدام و آماده تحویل"),
    ("delivery_proxy_verification", "اعتبارسنجی تحویل به غیر"),
    ("delivered_warranty_sms", "تحویل و گارانتی"),
    ("warranty_expiring", "یادآوری پایان گارانتی"),
    ("warranty_claim", "مراجعه گارانتی"),
    ("debt_reminder", "یادآوری بدهی"),
    ("check_due", "سررسید چک"),
    ("check_returned", "چک برگشتی"),
    ("subscription_expiring", "پایان دوره پنل یا ماژول"),
    ("payment_success", "پرداخت موفق"),
    ("custom_sms", "پیامک دستی یا گزارش عملیاتی"),
]

DEFAULTS = {
    "repair_no_action_ready": (
        "بدون اقدام و آماده تحویل",
        "%customer_name% عزیز؛ برای %device% با قبض %repair_code% اقدامی انجام نشد و دستگاه آماده تحویل است. %short_link%",
    ),
    "repair_coordination": (
        "هماهنگی با مشتری برای تعمیر",
        "%customer_name% عزیز؛ ادامه تعمیر قبض %repair_code% نیازمند هماهنگی است. %repair_result_note% %short_link%",
    ),
    "online_repair_verification": (
        "اعتبارسنجی تعمیرات آنلاین",
        "%verification_code% کد تایید درخواست تعمیر آنلاین در %site_name% است. اعتبار: %expires_minutes% دقیقه.",
    ),
    "theft_report_registered": (
        "ثبت گزارش سرقت",
        "%reporter_name% عزیز؛ گزارش سرقت IMEI %imei% در %site_name% ثبت شد. %theft_tracking_link%",
    ),
    "delivery_customer_with_amount": (
        "تحویل به مشتری با مبلغ",
        "%customer_name% عزیز؛ دستگاه قبض %repair_code% تحویل شد. مبلغ این قبض: %delivery_amount% تومان. %short_link%",
    ),
    "delivery_customer_without_amount": (
        "تحویل به مشتری بدون مبلغ",
        "%customer_name% عزیز؛ دستگاه قبض %repair_code% تحویل شد. %short_link%",
    ),
    "delivery_colleague_with_amount": (
        "تحویل به همکار با قیمت",
        "%colleague_name% عزیز؛ قبض %repair_code% به مبلغ %delivery_amount% تومان تحویل شد. %short_link%",
    ),
    "courier_request": (
        "درخواست پیک",
        "درخواست پیک برای قبض %repair_code% ثبت شد. مشتری: %customer_name%. %short_link%",
    ),
    "courier_handoff_workshop": (
        "تحویل از تعمیرگاه به پیک",
        "قبض %repair_code% از %workshop_name% به پیک %courier_name% تحویل شد. تماس پیک: %courier_phone%.",
    ),
    "courier_pickup_customer": (
        "دریافت دستگاه مشتری توسط پیک",
        "%customer_name% عزیز؛ پیک %courier_name% برای دریافت دستگاه قبض %repair_code% هماهنگ شد. تماس: %courier_phone%.",
    ),
    "subscription_expiring": (
        "نزدیک‌شدن پایان دوره پنل یا ماژول",
        "اعتبار %module_name% در %expiry_date% پایان می‌یابد؛ %days_remaining% روز باقی مانده است.",
    ),
}


def seed_missing(apps, schema_editor):
    SmsTemplate = apps.get_model("repairs", "SmsTemplate")
    for code, (title, body) in DEFAULTS.items():
        variables = ",".join(
            token.strip("%")
            for token in body.split()
            if token.startswith("%") and token.endswith("%")
        )
        SmsTemplate._base_manager.get_or_create(
            organization_id=None,
            code=code,
            defaults={
                "title": title,
                "body": body,
                "pattern_variables": variables,
                "send_mode": "text",
                "is_active": True,
                "send_automatically": False,
            },
        )


class Migration(migrations.Migration):
    dependencies = [("repairs", "0059_workshop_license_and_delivery_account_sms")]
    operations = [
        migrations.AlterField(
            model_name="smstemplate",
            name="code",
            field=models.CharField(choices=CHOICES, max_length=80),
        ),
        migrations.AlterField(
            model_name="repairnotification",
            name="kind",
            field=models.CharField(choices=NOTIFICATION_CHOICES, max_length=40),
        ),
        migrations.RunPython(seed_missing, migrations.RunPython.noop),
    ]
