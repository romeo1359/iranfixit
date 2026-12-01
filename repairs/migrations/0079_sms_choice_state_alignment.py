from django.db import migrations, models


SMS_TEMPLATE_CHOICES = [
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
    ("repair_failed_auction", "دعوت مشتری برای شرکت در مزایده هنگام تحویل"),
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
    ("customer_survey_invite", "دعوت مشتری به نظرسنجی پس از تحویل"),
    ("warranty_expiring", "یادآوری پایان گارانتی"),
    ("debt_reminder", "اعلان بدهی خودکار"),
    ("subscription_expiring", "نزدیک‌شدن پایان دوره پنل یا ماژول"),
    ("custom", "متن دستی"),
]

REPAIR_NOTIFICATION_CHOICES = [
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
    ("card_transfer_account", "ارسال اطلاعات کارت‌به‌کارت"),
    ("personal_payment_success", "پرداخت موفق لینک شخصی"),
    ("custom_sms", "پیامک دستی یا گزارش عملیاتی"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0078_repair_updated_at_schema_guard"),
    ]

    operations = [
        migrations.AlterField(
            model_name="repairnotification",
            name="kind",
            field=models.CharField(max_length=40, choices=REPAIR_NOTIFICATION_CHOICES),
        ),
        migrations.AlterField(
            model_name="smstemplate",
            name="code",
            field=models.CharField(max_length=80, choices=SMS_TEMPLATE_CHOICES),
        ),
        migrations.AlterField(
            model_name="smsscenariopreference",
            name="scenario_code",
            field=models.CharField(max_length=80, choices=SMS_TEMPLATE_CHOICES),
        ),
    ]
