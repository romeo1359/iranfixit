from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0103_alter_smsscenariopreference_scenario_code_and_more")]

    operations = [
        migrations.AddIndex(
            model_name="repairnotification",
            index=models.Index(
                fields=["organization", "channel", "created_at"],
                name="notif_org_channel_created",
            ),
        ),
        migrations.AddIndex(
            model_name="repairnotification",
            index=models.Index(
                fields=["organization", "channel", "delivery_status", "created_at"],
                name="notif_org_status_created",
            ),
        ),
    ]
