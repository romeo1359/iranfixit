from django.db import migrations


def forwards(apps, schema_editor):
    Lead = apps.get_model("repairs", "OnlineRepairLead")
    Option = apps.get_model("repairs", "RepairIssueOption")
    Link = apps.get_model("repairs", "OnlineRepairLeadIssue")
    for lead in Lead.objects.exclude(issue_option_ids=[]).iterator(chunk_size=250):
        raw_ids = lead.issue_option_ids if isinstance(lead.issue_option_ids, list) else []
        option_ids = []
        for value in raw_ids:
            try:
                option_ids.append(int(value))
            except (TypeError, ValueError):
                continue
        for option in Option.objects.filter(pk__in=option_ids).only("pk", "title"):
            Link.objects.get_or_create(
                lead_id=lead.pk,
                issue_option_id=option.pk,
                defaults={"title_snapshot": option.title},
            )


class Migration(migrations.Migration):
    dependencies = [("repairs", "0094_onlinerepairlead_canonical_model_key_and_more")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
