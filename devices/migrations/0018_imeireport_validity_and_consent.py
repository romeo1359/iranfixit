from datetime import timedelta

from django.db import migrations, models


def set_existing_validity(apps, schema_editor):
    Report = apps.get_model("devices", "ImeiReport")
    for report in Report.objects.filter(report_type="theft", valid_until__isnull=True).iterator():
        report.valid_until = report.created_at + timedelta(days=30)
        if report.valid_until <= report.created_at:
            report.valid_until = report.created_at + timedelta(days=30)
        report.save(update_fields=["valid_until"])


class Migration(migrations.Migration):
    dependencies = [("devices", "0017_tac_marketing_name_help_text")]
    operations = [
        migrations.AddField(model_name="imeireport", name="consent_ip", field=models.GenericIPAddressField(blank=True, null=True)),
        migrations.AddField(model_name="imeireport", name="incident_kind", field=models.CharField(choices=[("stolen", "سرقت شده"), ("lost", "مفقود شده")], default="stolen", max_length=20)),
        migrations.AddField(model_name="imeireport", name="last_renewed_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="imeireport", name="police_reported", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="imeireport", name="renewal_reminder_sent_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="imeireport", name="terms_accepted_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="imeireport", name="terms_version", field=models.CharField(blank=True, max_length=30)),
        migrations.AddField(model_name="imeireport", name="valid_until", field=models.DateTimeField(blank=True, db_index=True, null=True)),
        migrations.RunPython(set_existing_validity, migrations.RunPython.noop),
    ]
