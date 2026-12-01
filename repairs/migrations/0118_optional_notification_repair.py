import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0117_sms_event_customer_preferences"),
    ]

    operations = [
        migrations.AlterField(
            model_name="repairnotification",
            name="repair",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="notifications",
                to="repairs.repair",
            ),
        ),
    ]
