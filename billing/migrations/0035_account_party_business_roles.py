from django.db import migrations, models


def normalize_roles(apps, schema_editor):
    Party = apps.get_model("billing", "AccountParty")
    Party.objects.filter(kind="staff").update(kind="colleague")
    Party.objects.filter(kind="supplier").update(kind="internal_seller")
    Party.objects.filter(kind="other").update(kind="company")


class Migration(migrations.Migration):
    dependencies = [("billing", "0034_indexed_check_due_date")]
    operations = [
        migrations.RunPython(normalize_roles, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="accountparty",
            name="kind",
            field=models.CharField(
                choices=[
                    ("customer", "مشتری"),
                    ("colleague", "همکار"),
                    ("internal_seller", "فروشنده داخلی"),
                    ("company", "شرکت"),
                ],
                default="customer",
                max_length=20,
            ),
        ),
    ]
