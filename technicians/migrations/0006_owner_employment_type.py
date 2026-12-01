from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("technicians", "0005_registered_user_link")]
    operations = [
        migrations.AlterField(
            model_name="technician",
            name="employment_type",
            field=models.CharField(
                choices=[
                    ("owner", "مالک و تعمیرکار اصلی"),
                    ("inhouse", "داخلی"),
                    ("freelance", "همکار پروژه‌ای"),
                    ("contractor", "طرف قرارداد"),
                ],
                default="inhouse",
                max_length=20,
            ),
        ),
    ]
