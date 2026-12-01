from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0106_alter_smsscenariopreference_scenario_code_and_more")]

    operations = [
        migrations.AddField(
            model_name="repairfinancialsetting",
            name="weekly_debt_sms_enabled",
            field=models.BooleanField(
                default=False,
                help_text="ارسال خودکار یادآوری بدهی حداکثر یک بار در هر هفت روز",
            ),
        ),
    ]
