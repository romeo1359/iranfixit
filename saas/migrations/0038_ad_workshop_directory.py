from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0037_platform_branding_logo")]

    operations = [
        migrations.AlterField(
            model_name="platformadvertisement",
            name="display_page",
            field=models.CharField(
                choices=[
                    ("dashboard", "داشبورد"),
                    ("reception", "صفحه پذیرش"),
                    ("parts", "درخواست‌های قطعه"),
                    ("catalog", "کاتالوگ امکانات"),
                    ("workshops", "تعمیرگاه‌های همکار"),
                    ("all", "همه صفحات پنل"),
                ],
                db_index=True,
                default="dashboard",
                max_length=20,
            ),
        ),
    ]
