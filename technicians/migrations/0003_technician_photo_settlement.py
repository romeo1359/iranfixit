# Generated for IranFixit technician photo and practical settlement rules.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("technicians", "0002_technician_profile_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="technician",
            name="profile_image",
            field=models.ImageField(blank=True, null=True, upload_to="technicians/profiles/%Y/%m/"),
        ),
        migrations.AddField(
            model_name="technician",
            name="monthly_salary",
            field=models.DecimalField(decimal_places=2, default=0, help_text="حقوق ثابت ماهانه برای روش ثابت یا ترکیبی", max_digits=14),
        ),
        migrations.AddField(
            model_name="technician",
            name="settlement_note",
            field=models.TextField(blank=True, help_text="قواعد اختصاصی تسویه با این تعمیرکار"),
        ),
        migrations.AlterField(
            model_name="technician",
            name="default_fee",
            field=models.DecimalField(decimal_places=2, default=0, help_text="اجرت پیش‌فرض برای روش موردی", max_digits=14),
        ),
        migrations.AlterField(
            model_name="technician",
            name="settlement_method",
            field=models.CharField(choices=[("per_case", "اجرت موردی روی هر کار"), ("percent", "درصد از اجرت خدمات"), ("fixed_salary", "حقوق ثابت ماهانه"), ("mixed", "حقوق ثابت + کارانه/درصد")], default="per_case", max_length=20),
        ),
    ]
