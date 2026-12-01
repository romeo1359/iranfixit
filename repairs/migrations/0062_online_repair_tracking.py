import secrets
from django.db import migrations, models
import repairs.models


def make_code():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "IFR-" + "".join(secrets.choice(alphabet) for _ in range(12))


def fill_codes(apps, schema_editor):
    Lead = apps.get_model("repairs", "OnlineRepairLead")
    used = set(Lead.objects.exclude(tracking_code="").values_list("tracking_code", flat=True))
    for row in Lead.objects.filter(tracking_code="").only("pk"):
        code = make_code()
        while code in used:
            code = make_code()
        used.add(code)
        Lead.objects.filter(pk=row.pk).update(tracking_code=code)


class Migration(migrations.Migration):
    dependencies = [("repairs", "0061_security_and_tenant_hardening")]
    operations = [
        migrations.AddField(
            model_name="onlinerepairlead",
            name="tracking_code",
            field=models.CharField(blank=True, default="", editable=False, max_length=20),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="onlinerepairlead",
            name="tracking_notified_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(fill_codes, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="onlinerepairlead",
            name="tracking_code",
            field=models.CharField(db_index=True, default=repairs.models.generate_online_tracking_code, editable=False, max_length=20, unique=True),
        ),
    ]
