# Generated for IranFixit technician management.

import django.core.validators
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("technicians", "0001_initial"),
    ]

    operations = [
        migrations.AlterField(
            model_name="technician",
            name="skills",
            field=models.CharField(blank=True, max_length=240),
        ),
        migrations.AddField(
            model_name="technician",
            name="phone",
            field=models.CharField(blank=True, max_length=30),
        ),
        migrations.AddField(
            model_name="technician",
            name="second_phone",
            field=models.CharField(blank=True, max_length=30),
        ),
        migrations.AddField(
            model_name="technician",
            name="national_id",
            field=models.CharField(blank=True, max_length=10, validators=[django.core.validators.RegexValidator(r"^\d{10}$", "کد ملی باید دقیقاً ۱۰ رقم عددی باشد.")]),
        ),
        migrations.AddField(
            model_name="technician",
            name="email",
            field=models.EmailField(blank=True, max_length=254),
        ),
        migrations.AddField(
            model_name="technician",
            name="status",
            field=models.CharField(choices=[("active", "فعال"), ("inactive", "غیرفعال"), ("suspended", "تعلیق‌شده")], default="active", max_length=20),
        ),
        migrations.AddField(
            model_name="technician",
            name="employment_type",
            field=models.CharField(choices=[("inhouse", "داخلی"), ("freelance", "همکار پروژه‌ای"), ("contractor", "طرف قرارداد")], default="inhouse", max_length=20),
        ),
        migrations.AddField(
            model_name="technician",
            name="settlement_method",
            field=models.CharField(choices=[("per_case", "اجرت موردی"), ("percent", "درصدی"), ("fixed_salary", "حقوق ثابت"), ("mixed", "ترکیبی")], default="per_case", max_length=20),
        ),
        migrations.AddField(
            model_name="technician",
            name="commission_percent",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=5),
        ),
        migrations.AddField(
            model_name="technician",
            name="default_fee",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=14),
        ),
        migrations.AddField(
            model_name="technician",
            name="bank_card",
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.AddField(
            model_name="technician",
            name="address",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="technician",
            name="note",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="technician",
            name="created_at",
            field=models.DateTimeField(auto_now_add=True, default=django.utils.timezone.now),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="technician",
            name="updated_at",
            field=models.DateTimeField(auto_now=True),
        ),
        migrations.AlterModelOptions(
            name="technician",
            options={"ordering": ["status", "name"], "verbose_name": "تعمیرکار", "verbose_name_plural": "تعمیرکارها"},
        ),
    ]
