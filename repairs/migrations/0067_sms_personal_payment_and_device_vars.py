from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0066_online_offer_sms_audit")]
    operations = [
        migrations.AlterField(
            model_name="smstemplate",
            name="code",
            field=models.CharField(choices=[
                ("otp_registration", "اعتبارسنجی ثبت‌نام ۴ رقمی"), ("password_reset_code", "اعتبارسنجی فراموشی رمز ۶ رقمی"),
                ("online_repair_verification", "اعتبارسنجی تعمیرات آنلاین"), ("theft_report_registered", "ثبت گزارش سرقت"),
                ("theft_report_verification", "اعتبارسنجی سرقت ۵ رقمی"), ("delivery_proxy_verification", "اعتبارسنجی تحویل به غیر"),
                ("theft_report_tracking", "لینک پیگیری گزارش سرقت"), ("repair_received", "پذیرش جدید"),
                ("repair_success_ready", "تعمیر موفق و آماده تحویل"), ("repair_failed_ready", "تعمیر ناموفق و آماده تحویل"),
                ("repair_no_action_ready", "بدون اقدام و آماده تحویل"), ("repair_coordination", "هماهنگی برای ادامه تعمیر"),
                ("repair_failed_auction", "دعوت تعمیر ناموفق به مزایده"), ("waiting_part_customer", "اعلان وضعیت درخواست قطعه"),
                ("delivery_customer_with_amount", "تحویل به مشتری با مبلغ"), ("delivery_customer_without_amount", "تحویل به مشتری بدون مبلغ"),
                ("delivery_colleague_with_amount", "تحویل به همکار با قیمت"), ("courier_request", "درخواست پیک"),
                ("courier_handoff_workshop", "تحویل از تعمیرگاه به پیک"), ("courier_pickup_customer", "دریافت دستگاه مشتری توسط پیک"),
                ("payment_success", "پرداخت موفق"), ("personal_payment_success", "پرداخت موفق لینک شخصی"),
                ("check_due", "سررسید چک"), ("check_returned", "اطلاع چک برگشتی"), ("ready_customer", "آماده تحویل"),
                ("delivered_warranty", "تحویل و گارانتی"), ("delivery_account_summary", "خلاصه حساب هنگام تحویل"),
                ("warranty_expiring", "یادآوری پایان گارانتی"), ("debt_reminder", "اعلان بدهی خودکار"),
                ("subscription_expiring", "نزدیک‌شدن پایان دوره پنل یا ماژول"), ("custom", "متن دستی")
            ], max_length=80),
        ),
    ]
