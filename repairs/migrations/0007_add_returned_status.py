from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0006_repairnotification_customerrepairrequest"),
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
                    ("returned", "returned"),
                    ("delivered", "delivered"),
                ],
                default="received",
                max_length=20,
            ),
        ),
    ]
