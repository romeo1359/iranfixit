import uuid
from decimal import Decimal

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


QUALITY_LABELS = {
    "original": "اصلی",
    "high_copy": "های‌کپی",
    "copy": "کپی",
    "used": "استوک",
    "other": "سایر",
}


def link_inventory_to_master_data(apps, schema_editor):
    inventory_part = apps.get_model("repairs", "InventoryPart")
    if inventory_part._meta.db_table not in schema_editor.connection.introspection.table_names():
        return

    catalog_item = apps.get_model("saas", "PlatformCatalogItem")
    adoption = apps.get_model("saas", "MasterItemAdoption")
    movement = apps.get_model("repairs", "InventoryMovement")
    issue_cost = apps.get_model("repairs", "RepairIssueCost")

    for part in inventory_part.objects.select_related("legacy_category").order_by("id"):
        category = part.legacy_category.title if part.legacy_category_id else "بدون دسته"
        candidates = catalog_item.objects.filter(item_type="part_item", name__iexact=part.legacy_name)
        master = candidates.filter(category=category).first() or candidates.first()
        if master is None:
            master = catalog_item.objects.create(
                item_type="part_item",
                name=part.legacy_name or f"قطعه قدیمی {part.pk}",
                code=f"MST-LEGACY-{uuid.uuid4().hex[:12].upper()}",
                category=category,
                part_quality=QUALITY_LABELS.get(part.legacy_quality, part.legacy_quality),
                compatible_brands=part.legacy_compatible_brands,
                compatible_models=part.legacy_compatible_models,
                has_color_variant=part.legacy_has_color_variant,
                color_options=part.legacy_color_options,
                description="انتقال خودکار از انبار قدیمی؛ نیازمند بازبینی سوپرادمین.",
                is_active=True,
            )
        else:
            updates = {}
            if not master.part_quality:
                updates["part_quality"] = QUALITY_LABELS.get(part.legacy_quality, part.legacy_quality)
            if not master.compatible_brands and part.legacy_compatible_brands:
                updates["compatible_brands"] = part.legacy_compatible_brands
            if not master.compatible_models and part.legacy_compatible_models:
                updates["compatible_models"] = part.legacy_compatible_models
            if not master.color_options and part.legacy_color_options:
                updates["color_options"] = part.legacy_color_options
                updates["has_color_variant"] = part.legacy_has_color_variant
            if updates:
                catalog_item.objects.filter(pk=master.pk).update(**updates)

        canonical = inventory_part.objects.filter(
            organization_id=part.organization_id,
            master_item_id=master.pk,
        ).exclude(pk=part.pk).first()
        if canonical:
            old_quantity = canonical.quantity or Decimal("0")
            extra_quantity = part.quantity or Decimal("0")
            combined_quantity = old_quantity + extra_quantity
            combined_value = old_quantity * (canonical.avg_buy_price or Decimal("0"))
            combined_value += extra_quantity * (part.avg_buy_price or Decimal("0"))
            canonical.quantity = combined_quantity
            if combined_quantity > 0:
                canonical.avg_buy_price = combined_value / combined_quantity
            canonical.sale_price = part.sale_price or canonical.sale_price
            canonical.min_stock = max(canonical.min_stock or 0, part.min_stock or 0)
            canonical.is_active = canonical.is_active or part.is_active
            if part.note and part.note not in (canonical.note or ""):
                canonical.note = "\n".join(x for x in [canonical.note, part.note] if x)
            canonical.save(update_fields=[
                "quantity", "avg_buy_price", "sale_price", "min_stock", "is_active", "note", "updated_at"
            ])
            movement.objects.filter(part_id=part.pk).update(part_id=canonical.pk)
            issue_cost.objects.filter(inventory_part_id=part.pk).update(inventory_part_id=canonical.pk)
            part.delete()
            linked_part = canonical
        else:
            part.master_item_id = master.pk
            part.save(update_fields=["master_item"])
            linked_part = part

        if linked_part.organization_id:
            adoption.objects.update_or_create(
                master_item_id=master.pk,
                organization_id=linked_part.organization_id,
                defaults={"is_active": linked_part.is_active},
            )


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0039_onlinerepairlead_customer_notified_at_and_more"),
        ("saas", "0015_masteritemadoption_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RenameField(model_name="inventorypart", old_name="category", new_name="legacy_category"),
        migrations.RenameField(model_name="inventorypart", old_name="color_options", new_name="legacy_color_options"),
        migrations.RenameField(model_name="inventorypart", old_name="compatible_brands", new_name="legacy_compatible_brands"),
        migrations.RenameField(model_name="inventorypart", old_name="compatible_models", new_name="legacy_compatible_models"),
        migrations.RenameField(model_name="inventorypart", old_name="has_color_variant", new_name="legacy_has_color_variant"),
        migrations.RenameField(model_name="inventorypart", old_name="name", new_name="legacy_name"),
        migrations.RenameField(model_name="inventorypart", old_name="quality", new_name="legacy_quality"),
        migrations.RenameField(model_name="inventorypart", old_name="sku", new_name="legacy_sku"),
        migrations.AddField(
            model_name="inventorypart",
            name="created_by",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="created_inventory_items", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name="inventorypart",
            name="master_item",
            field=models.ForeignKey(blank=True, limit_choices_to={"item_type": "part_item"}, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="user_inventories", to="saas.platformcatalogitem"),
        ),
        migrations.RunPython(link_inventory_to_master_data, migrations.RunPython.noop),
        migrations.AlterModelOptions(
            name="inventorypart",
            options={"ordering": ["legacy_name"], "verbose_name": "قطعه انبار", "verbose_name_plural": "قطعات انبار"},
        ),
        migrations.AlterField(
            model_name="inventorypart",
            name="legacy_name",
            field=models.CharField(default="", max_length=180),
        ),
        migrations.AddConstraint(
            model_name="inventorypart",
            constraint=models.UniqueConstraint(condition=models.Q(("master_item__isnull", False)), fields=("organization", "master_item"), name="inventory_unique_org_master_item"),
        ),
    ]
