from django.db import migrations


ROLE_GROUPS = [
    "پنل: مدیر کل",
    "پنل: مدیر",
    "پنل: پذیرش",
    "پنل: مالی",
    "پنل: تکنسین",
    "پنل: پیک",
]


def create_panel_role_groups(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for name in ROLE_GROUPS:
        Group.objects.get_or_create(name=name)


def remove_panel_role_groups(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Group.objects.filter(name__in=ROLE_GROUPS).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("repairs", "0027_alter_smsprovidersetting_provider"),
    ]

    operations = [
        migrations.RunPython(create_panel_role_groups, remove_panel_role_groups),
    ]
