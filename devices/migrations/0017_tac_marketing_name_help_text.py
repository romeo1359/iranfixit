from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("devices", "0016_imei_report_approval"),
    ]

    operations = [
        migrations.AlterField(
            model_name="tacdeviceidentity",
            name="marketing_name",
            field=models.CharField(
                blank=True,
                help_text="عنوان مدل در مخزن",
                max_length=160,
            ),
        ),
    ]
