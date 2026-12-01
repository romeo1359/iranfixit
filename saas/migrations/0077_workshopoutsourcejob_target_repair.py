from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("saas", "0071_server_workshop_outsource_workflow"),
    ]

    operations = [
        migrations.AddField(
            model_name="workshopoutsourcejob",
            name="target_repair_id",
            field=models.PositiveBigIntegerField(blank=True, null=True, unique=True),
        ),
    ]
