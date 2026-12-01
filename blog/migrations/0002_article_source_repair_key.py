from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("blog", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="article",
            name="source_repair_key",
            field=models.CharField(
                blank=True,
                editable=False,
                help_text="کلید هش‌شده برای جلوگیری از ثبت تکراری تجربه تعمیر؛ شناسه پذیرش ذخیره نمی‌شود.",
                max_length=64,
                null=True,
                unique=True,
                verbose_name="کلید ناشناس تجربه تعمیر",
            ),
        ),
    ]
