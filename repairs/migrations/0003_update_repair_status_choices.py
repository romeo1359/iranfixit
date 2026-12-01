from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0002_repair_code"),
    ]

    operations = [
        migrations.AlterField(
            model_name="repair",
            name="status",
            field=models.CharField(
                choices=[
                    ("received", "received"),
                    ("waiting_coordination", "waiting_coordination"),
                    ("waiting_part", "waiting_part"),
                    ("checking", "checking"),
                    ("repairing", "repairing"),
                    ("done", "done"),
                    ("delivered", "delivered"),
                ],
                default="received",
                max_length=20,
            ),
        ),
    ]
