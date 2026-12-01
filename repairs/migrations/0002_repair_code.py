import random

from django.db import migrations, models


def make_code(Repair):
    while True:
        code = "".join(str(random.randint(0, 9)) for _ in range(10))
        if not Repair.objects.filter(code=code).exists():
            return code


def populate_codes(apps, schema_editor):
    Repair = apps.get_model("repairs", "Repair")
    for repair in Repair.objects.filter(code__isnull=True):
        repair.code = make_code(Repair)
        repair.save(update_fields=["code"])


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="repair",
            name="code",
            field=models.CharField(blank=True, max_length=10, null=True, unique=True),
        ),
        migrations.RunPython(populate_codes, migrations.RunPython.noop),
    ]
