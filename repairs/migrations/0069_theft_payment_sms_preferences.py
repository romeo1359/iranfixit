import uuid
from django.db import migrations, models
import django.db.models.deletion
import repairs.models


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0020_unique_open_personal_payment"),
        ("devices", "0015_imei_theft_sighting"),
        ("repairs", "0068_online_repair_connection"),
        ("saas", "0034_theft_report_setting"),
    ]
    operations = [
        migrations.AlterField(
            model_name="smstemplate", name="code",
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
                ("payment_success", "پرداخت موفق"), ("check_due", "سررسید چک"), ("check_returned", "اطلاع چک برگشتی"),
                ("ready_customer", "آماده تحویل"), ("delivered_warranty", "تحویل و گارانتی"),
                ("delivery_account_summary", "خلاصه حساب هنگام تحویل"), ("customer_survey_invite", "دعوت مشتری به نظرسنجی پس از تحویل"),
                ("warranty_expiring", "یادآوری پایان گارانتی"), ("debt_reminder", "اعلان بدهی خودکار"),
                ("subscription_expiring", "نزدیک‌شدن پایان دوره پنل یا ماژول"), ("custom", "متن دستی")
            ], max_length=80),
        ),
        migrations.CreateModel(
            name="SmsScenarioPreference",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("scenario_code", models.CharField(choices=[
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
                    ("payment_success", "پرداخت موفق"), ("check_due", "سررسید چک"), ("check_returned", "اطلاع چک برگشتی"),
                    ("ready_customer", "آماده تحویل"), ("delivered_warranty", "تحویل و گارانتی"),
                    ("delivery_account_summary", "خلاصه حساب هنگام تحویل"), ("customer_survey_invite", "دعوت مشتری به نظرسنجی پس از تحویل"),
                    ("warranty_expiring", "یادآوری پایان گارانتی"), ("debt_reminder", "اعلان بدهی خودکار"),
                    ("subscription_expiring", "نزدیک‌شدن پایان دوره پنل یا ماژول"), ("custom", "متن دستی")
                ], max_length=80)),
                ("is_enabled", models.BooleanField(default=True)),
                ("send_automatically", models.BooleanField(default=True)),
                ("send_mode", models.CharField(choices=[("inherit", "طبق تنظیم سراسری"), ("text", "متن عادی"), ("pattern", "پترن خدماتی")], default="inherit", max_length=20)),
                ("pattern_code_override", models.CharField(blank=True, max_length=120)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("organization", models.ForeignKey(blank=True, db_index=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="repairs_smsscenariopreference_records", to="saas.organization")),
            ],
            options={"verbose_name": "تنظیم پیامک رویداد", "verbose_name_plural": "تنظیمات پیامک رویدادها", "ordering": ["scenario_code"]},
        ),
        migrations.AddConstraint(model_name="smsscenariopreference", constraint=models.UniqueConstraint(fields=("organization", "scenario_code"), name="sms_scenario_org_code_unique")),
        migrations.CreateModel(
            name="TheftReportPayment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.UUIDField(db_index=True, default=uuid.uuid4, editable=False, unique=True)),
                ("imei", models.CharField(db_index=True, max_length=15)),
                ("customer_name", models.CharField(max_length=180)),
                ("customer_phone", models.CharField(db_index=True, max_length=20)),
                ("gateway_code", models.CharField(max_length=20)),
                ("amount_toman", models.DecimalField(decimal_places=2, max_digits=14)),
                ("order_id", models.CharField(default=repairs.models.generate_theft_payment_order_id, editable=False, max_length=32, unique=True)),
                ("status", models.CharField(choices=[("created", "ایجاد شده"), ("pending", "در انتظار نتیجه"), ("paid", "پرداخت موفق"), ("failed", "ناموفق"), ("canceled", "لغو شده"), ("expired", "منقضی شده")], db_index=True, default="created", max_length=20)),
                ("authority", models.CharField(blank=True, max_length=180)), ("token", models.CharField(blank=True, max_length=300)),
                ("reference_id", models.CharField(blank=True, max_length=180)), ("sale_reference_id", models.CharField(blank=True, max_length=180)),
                ("card_pan", models.CharField(blank=True, max_length=80)), ("protected_form_payload", models.TextField(blank=True)),
                ("request_payload", models.JSONField(blank=True, default=dict)), ("response_payload", models.JSONField(blank=True, default=dict)),
                ("callback_payload", models.JSONField(blank=True, default=dict)), ("failure_message", models.CharField(blank=True, max_length=500)),
                ("paid_at", models.DateTimeField(blank=True, null=True)), ("verified_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)),
                ("gateway_setting", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="theft_report_transactions", to="billing.paymentgatewaysetting")),
                ("organization", models.ForeignKey(blank=True, db_index=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="repairs_theftreportpayment_records", to="saas.organization")),
                ("report", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="payment_transaction", to="devices.imeireport")),
            ],
            options={"verbose_name": "پرداخت گزارش سرقت", "verbose_name_plural": "پرداخت‌های گزارش سرقت", "ordering": ["-created_at"]},
        ),
        migrations.AddIndex(model_name="theftreportpayment", index=models.Index(fields=["imei", "status", "created_at"], name="repair_theftpay_imei_status")),
        migrations.AddIndex(model_name="theftreportpayment", index=models.Index(fields=["gateway_code", "created_at"], name="repair_theftpay_gateway")),
        migrations.AddConstraint(model_name="theftreportpayment", constraint=models.UniqueConstraint(condition=models.Q(status__in=["created", "pending"]), fields=("imei",), name="repairs_unique_open_theft_payment")),
    ]
