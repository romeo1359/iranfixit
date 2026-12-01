import re
import unicodedata
import uuid

from django.db import migrations, models
from django.utils.text import slugify


ALIASES = {
    "samsung": "samsung", "سامسونگ": "samsung",
    "xiaomi": "xiaomi", "شیائومی": "xiaomi", "شیاومی": "xiaomi",
    "apple": "apple", "اپل": "apple", "huawei": "huawei", "هواوی": "huawei",
    "honor": "honor", "آنر": "honor", "nokia": "nokia", "نوکیا": "nokia",
}


def normalize(value):
    value = unicodedata.normalize("NFKC", str(value or "")).translate(str.maketrans({"ي": "ی", "ك": "ک", "ة": "ه", "‌": " "}))
    value = re.sub(r"[^\w\u0600-\u06ff+.-]+", " ", value.casefold(), flags=re.UNICODE)
    return " ".join(value.split())


def brand_key(value):
    return ALIASES.get(normalize(value), normalize(value))


def forwards(apps, schema_editor):
    Item = apps.get_model("saas", "PlatformCatalogItem")
    used_keys = set(Item.objects.exclude(canonical_key__isnull=True).values_list("canonical_key", flat=True))
    for item in Item.objects.order_by("pk").iterator(chunk_size=500):
        changed = []
        if not item.canonical_id:
            item.canonical_id = uuid.uuid4()
            changed.append("canonical_id")
        normalized = normalize(item.name)
        if item.normalized_name != normalized:
            item.normalized_name = normalized
            changed.append("normalized_name")
        if not item.canonical_key:
            token = slugify(brand_key(item.name) if item.item_type == "device_brand" else normalized, allow_unicode=True).replace("-", "_") or "unknown"
            if item.item_type == "device_brand":
                key = f"brand:{token}"
            elif item.item_type == "customer_issue":
                key = f"issue:{token}"
            elif item.item_type == "device_model":
                parent = slugify(brand_key(item.parent_name), allow_unicode=True).replace("-", "_") or "unknown"
                key = f"model:{parent}:{token}"
            else:
                key = f"{item.item_type}:{token}"
            # A collision is evidence of ambiguity. Keep NULL instead of merging.
            if key not in used_keys:
                item.canonical_key = key[:240]
                used_keys.add(item.canonical_key)
                changed.append("canonical_key")
        if changed:
            item.save(update_fields=changed)

    brands = list(Item.objects.filter(item_type="device_brand"))
    brand_map = {}
    for brand in brands:
        brand_map.setdefault(brand_key(brand.name), []).append(brand)
    for model in Item.objects.filter(item_type="device_model", parent__isnull=True).iterator(chunk_size=500):
        matches = brand_map.get(brand_key(model.parent_name), [])
        if len(matches) == 1:
            model.parent_id = matches[0].pk
            model.save(update_fields=["parent"])


class Migration(migrations.Migration):
    # PostgreSQL cannot ALTER this referenced table while the data backfill has
    # pending FK trigger events in the same transaction. Each operation is
    # committed before the final NOT NULL/UNIQUE alteration.
    atomic = False
    dependencies = [("saas", "0054_platformcatalogitem_canonical_id_and_more")]
    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="platformcatalogitem",
            name="canonical_id",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
    ]
