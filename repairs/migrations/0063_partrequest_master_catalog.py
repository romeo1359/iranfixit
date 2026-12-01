from django.db import migrations, models
import django.db.models.deletion


def backfill_part_categories(apps, schema_editor):
    PartRequest = apps.get_model("repairs", "PartRequest")
    Catalog = apps.get_model("saas", "PlatformCatalogItem")
    for request in PartRequest.objects.filter(master_item__isnull=True).iterator():
        item = Catalog.objects.filter(item_type="part_item", name__iexact=request.part_name, is_active=True).first()
        updates = []
        if item:
            request.master_item_id = item.id
            request.part_category = item.category or ""
            updates.extend(["master_item", "part_category"])
        elif not request.part_category:
            note = request.note or ""
            marker = "دسته قطعه: "
            if marker in note:
                request.part_category = note.split(marker, 1)[1].splitlines()[0].strip()[:160]
                updates.append("part_category")
        if updates:
            request.save(update_fields=updates)


class Migration(migrations.Migration):
    dependencies = [("repairs", "0062_online_repair_tracking"), ("saas", "0031_platform_branding_home_seo")]
    operations = [
        migrations.AddField(model_name="partrequest", name="master_item", field=models.ForeignKey(blank=True, limit_choices_to={"item_type": "part_item"}, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="part_requests", to="saas.platformcatalogitem")),
        migrations.AddField(model_name="partrequest", name="part_category", field=models.CharField(blank=True, max_length=160)),
        migrations.RunPython(backfill_part_categories, migrations.RunPython.noop),
    ]
