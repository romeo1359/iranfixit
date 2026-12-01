from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("devices", "0007_device_organization"),
    ]

    operations = [
        migrations.AlterField(
            model_name="tacdeviceidentity",
            name="source",
            field=models.CharField(
                choices=[
                    ("external", "تأییدشده API"),
                    ("history", "سوابق پذیرش"),
                    ("manual", "تأیید دستی سوپرادمین"),
                    ("catalog", "کاتالوگ داخلی"),
                    ("pending_review", "در انتظار تأیید سوپرادمین"),
                ],
                default="history",
                max_length=20,
            ),
        ),
    ]
