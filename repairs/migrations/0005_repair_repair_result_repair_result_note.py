from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0004_repairissuecost"),
    ]

    operations = [
        migrations.AddField(
            model_name="repair",
            name="repair_result",
            field=models.CharField(choices=[("pending", "در جریان"), ("success", "موفق"), ("failed", "ناموفق"), ("no_action", "بدون اقدام")], default="pending", max_length=20),
        ),
        migrations.AddField(
            model_name="repair",
            name="result_note",
            field=models.TextField(blank=True),
        ),
    ]
