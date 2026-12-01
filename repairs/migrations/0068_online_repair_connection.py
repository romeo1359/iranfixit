from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("repairs", "0067_sms_personal_payment_and_device_vars"),
        ("saas", "0033_personal_payment_link"),
    ]

    operations = [
        migrations.AddField(
            model_name="onlinerepairoffer",
            name="accepted_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="onlinerepairoffer",
            name="contact_shared_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="onlinerepairlead",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "پیش‌نویس"),
                    ("otp_sent", "کد تایید ارسال شده"),
                    ("proposal_open", "منتشر شده برای قیمت‌دهی تعمیرگاه‌ها"),
                    ("priced", "دارای پیشنهاد قیمت"),
                    ("customer_notified", "اطلاع‌رسانی به مشتری انجام شد"),
                    ("matched", "ارتباط با تعمیرگاه تأیید شد"),
                    ("converted", "تبدیل به پذیرش شد"),
                    ("expired", "منقضی شده"),
                ],
                default="draft",
                max_length=20,
            ),
        ),
        migrations.CreateModel(
            name="OnlineRepairConnection",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("customer_name", models.CharField(max_length=180)),
                ("customer_phone", models.CharField(db_index=True, max_length=20)),
                ("status", models.CharField(choices=[("active", "ارتباط فعال"), ("closed", "بسته شده")], db_index=True, default="active", max_length=20)),
                ("established_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("customer_user", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="online_repair_connections", to=settings.AUTH_USER_MODEL)),
                ("lead", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="connection", to="repairs.onlinerepairlead")),
                ("offer", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="connection", to="repairs.onlinerepairoffer")),
                ("organization", models.ForeignKey(blank=True, db_index=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="repairs_onlinerepairconnection_records", to="saas.organization")),
                ("workshop", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="online_repair_connections", to="saas.organization")),
            ],
            options={
                "verbose_name": "ارتباط درخواست آنلاین با تعمیرگاه",
                "verbose_name_plural": "ارتباط‌های درخواست آنلاین با تعمیرگاه",
                "ordering": ["-established_at"],
            },
        ),
        migrations.AddIndex(
            model_name="onlinerepairconnection",
            index=models.Index(fields=["workshop", "status", "established_at"], name="repairs_onl_worksho_4f2bf1_idx"),
        ),
    ]
