from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0101_alter_workshopprofile_name"),
    ]

    operations = [
        migrations.AddField(
            model_name="smsprovidersetting",
            name="ticket_admin_phone",
            field=models.CharField(blank=True, max_length=20),
        ),
    ]
