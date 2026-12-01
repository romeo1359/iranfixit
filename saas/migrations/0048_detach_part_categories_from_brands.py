from django.db import migrations


def detach_part_categories(apps, schema_editor):
    PlatformCatalogItem = apps.get_model("saas", "PlatformCatalogItem")
    PlatformCatalogItem.objects.filter(item_type="part_category").update(
        parent_name="",
        compatible_brands="",
        compatible_models="",
    )


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0047_platform_ai_connection_status"),
    ]

    operations = [
        migrations.RunPython(detach_part_categories, migrations.RunPython.noop),
    ]
