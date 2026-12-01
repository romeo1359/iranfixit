from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0115_repair_outsourced_status"),
    ]

    operations = [
        migrations.AlterField(
            model_name="repairnotification",
            name="link",
            field=models.URLField(blank=True, max_length=500),
        ),
    ]
