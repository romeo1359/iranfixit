from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0053_theft_ack_sms_pattern")]

    operations = [
        migrations.AddField(
            model_name="partrequestchatmessage",
            name="is_system",
            field=models.BooleanField(db_index=True, default=False),
        ),
    ]
