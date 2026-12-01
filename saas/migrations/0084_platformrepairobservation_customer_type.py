from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("saas", "0083_platformrepairimeihistory"),
    ]

    operations = [
        migrations.AddField(
            model_name="platformrepairobservation",
            name="is_colleague",
            field=models.BooleanField(default=True),
        ),
    ]
