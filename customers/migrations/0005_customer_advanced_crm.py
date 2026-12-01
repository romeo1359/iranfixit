# Generated for IranFixit advanced customer management.

import django.core.validators
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("customers", "0004_customer_postal_code_customer_second_phone"),
    ]

    operations = [
        migrations.AddField(
            model_name="customer",
            name="national_id",
            field=models.CharField(blank=True, max_length=10, validators=[django.core.validators.RegexValidator(r"^\d{10}$", "کد ملی باید دقیقاً ۱۰ رقم عددی باشد.")]),
        ),
        migrations.AddField(
            model_name="customer",
            name="email",
            field=models.EmailField(blank=True, max_length=254),
        ),
        migrations.AddField(
            model_name="customer",
            name="birth_date",
            field=models.CharField(blank=True, help_text="تاریخ شمسی مثل ۱۴۰۳/۰۱/۰۱", max_length=20),
        ),
        migrations.AddField(
            model_name="customer",
            name="status",
            field=models.CharField(choices=[("active", "فعال"), ("vip", "ویژه"), ("blocked", "مسدود"), ("inactive", "غیرفعال")], default="active", max_length=20),
        ),
        migrations.AddField(
            model_name="customer",
            name="source",
            field=models.CharField(choices=[("walkin", "مراجعه حضوری"), ("online", "درخواست آنلاین"), ("referral", "معرفی‌شده"), ("colleague", "همکار"), ("instagram", "اینستاگرام"), ("other", "سایر")], default="walkin", max_length=20),
        ),
        migrations.AddField(
            model_name="customer",
            name="tags",
            field=models.CharField(blank=True, help_text="برچسب‌ها را با ویرگول جدا کنید.", max_length=240),
        ),
        migrations.AddField(
            model_name="customer",
            name="credit_limit",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=14),
        ),
        migrations.AddField(
            model_name="customer",
            name="note",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="customer",
            name="created_at",
            field=models.DateTimeField(auto_now_add=True, default=django.utils.timezone.now),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="customer",
            name="updated_at",
            field=models.DateTimeField(auto_now=True),
        ),
        migrations.AlterModelOptions(
            name="customer",
            options={"ordering": ["name", "phone"], "verbose_name": "مشتری", "verbose_name_plural": "مشتریان"},
        ),
    ]
