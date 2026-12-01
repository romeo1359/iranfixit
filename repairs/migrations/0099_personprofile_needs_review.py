from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0098_legacy_import_audit"),
    ]

    operations = [
        migrations.AddField(
            model_name="personprofile",
            name="needs_review",
            field=models.BooleanField(db_index=True, default=False),
        ),
    ]
