import re

from django.db import migrations, models


PERCENT_RE = re.compile(r"%([A-Za-z][A-Za-z0-9_]{2,39})%")
LEGACY_RE = re.compile(r"\{([A-Za-z][A-Za-z0-9_]{2,39})\}")


def migrate_pattern_tokens(apps, schema_editor):
    SmsTemplate = apps.get_model("repairs", "SmsTemplate")
    for template in SmsTemplate.objects.all().iterator():
        body = template.body or ""
        body = LEGACY_RE.sub(lambda match: f"%{match.group(1)}%", body)
        body = body.replace("%online_link%", "%short_link%")
        ordered = []
        for name in PERCENT_RE.findall(body):
            if name not in ordered:
                ordered.append(name)
        changed = []
        if template.body != body:
            template.body = body
            changed.append("body")
        variables = ",".join(ordered)
        if template.pattern_variables != variables:
            template.pattern_variables = variables
            changed.append("pattern_variables")
        if changed:
            template.save(update_fields=changed)


class Migration(migrations.Migration):
    dependencies = [("repairs", "0054_part_chat_system_message")]

    operations = [
        migrations.AlterField(
            model_name="smstemplate",
            name="pattern_variables",
            field=models.CharField(
                blank=True,
                help_text="ترتیب متغیرها به‌صورت خودکار از متن پترن استخراج می‌شود؛ مانند customer_name,repair_code",
                max_length=500,
            ),
        ),
        migrations.AlterField(
            model_name="smstemplate",
            name="body",
            field=models.TextField(
                help_text="متغیرهای پترن باید بین علامت درصد باشند؛ مانند %customer_name%، %repair_code% و %verification_code%.",
            ),
        ),
        migrations.RunPython(migrate_pattern_tokens, migrations.RunPython.noop),
    ]
