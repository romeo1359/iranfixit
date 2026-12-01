from django.db import migrations, models


def dedupe_sms_templates(apps, schema_editor):
    SmsTemplate = apps.get_model("repairs", "SmsTemplate")
    for organization_id in SmsTemplate.objects.values_list("organization_id", flat=True).distinct():
        codes = (
            SmsTemplate.objects.filter(organization_id=organization_id)
            .values_list("code", flat=True)
            .distinct()
        )
        for code in codes:
            rows = list(SmsTemplate.objects.filter(organization_id=organization_id, code=code).order_by("id"))
            if len(rows) <= 1:
                continue
            keeper = rows[0]
            for duplicate in rows[1:]:
                changed = []
                for field in ["title", "body", "send_mode", "pattern_code", "pattern_variables"]:
                    if not getattr(keeper, field) and getattr(duplicate, field):
                        setattr(keeper, field, getattr(duplicate, field))
                        changed.append(field)
                if duplicate.is_active and not keeper.is_active:
                    keeper.is_active = True
                    changed.append("is_active")
                if duplicate.send_automatically and not keeper.send_automatically:
                    keeper.send_automatically = True
                    changed.append("send_automatically")
                duplicate.delete()
                if changed:
                    keeper.save(update_fields=list(set(changed + ["updated_at"])))


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0042_partrequestchatmessage"),
    ]

    operations = [
        migrations.RunPython(dedupe_sms_templates, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="smstemplate",
            constraint=models.UniqueConstraint(fields=("code",), condition=models.Q(organization__isnull=True), name="sms_template_public_code_unique"),
        ),
    ]
