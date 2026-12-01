from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0114_theft_payment_reward_split"),
    ]

    operations = [
        migrations.AlterField(
            model_name="repair",
            name="status",
            field=models.CharField(
                choices=[
                    ("received", "پذیرش اولیه"),
                    ("waiting_coordination", "منتظر هماهنگی"),
                    ("waiting_part", "منتظر قطعه"),
                    ("checking", "در حال بررسی"),
                    ("repairing", "در حال تعمیر"),
                    ("outsourced", "واسپاری"),
                    ("done", "آماده تحویل"),
                    ("returned", "مرجوعی"),
                    ("delivered", "تحویل شده"),
                ],
                default="received",
                max_length=20,
            ),
        ),
    ]
