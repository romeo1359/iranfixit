from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0036_partrequest_batch_partoffer_delivery"),
    ]

    operations = [
        migrations.AlterField(
            model_name="otpchallenge",
            name="purpose",
            field=models.CharField(choices=[("register", "ثبت‌نام"), ("password_reset", "بازیابی رمز عبور"), ("theft_report", "تأیید گزارش سرقت")], db_index=True, max_length=30),
        ),
    ]
