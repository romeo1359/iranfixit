import re
import unicodedata
import uuid

from django.db import migrations
from django.utils.text import slugify


CATEGORY = "لوازم جانبی موبایل"
PARTS = [
    ("کلگی شارژ USB-A", "ACC-CHG-USBA"),
    ("کلگی شارژ USB-C", "ACC-CHG-USBC"),
    ("کلگی شارژ سامسونگ ۱۵ وات", "ACC-SAM-15W"),
    ("کلگی شارژ سامسونگ ۲۵ وات", "ACC-SAM-25W"),
    ("کلگی شارژ سامسونگ ۴۵ وات", "ACC-SAM-45W"),
    ("کلگی شارژ اپل ۵ وات", "ACC-APL-5W"),
    ("کلگی شارژ اپل ۲۰ وات", "ACC-APL-20W"),
    ("کلگی شارژ اپل ۳۰ وات", "ACC-APL-30W"),
    ("کلگی شارژ شیائومی ۳۳ وات", "ACC-MI-33W"),
    ("کلگی شارژ شیائومی ۶۷ وات", "ACC-MI-67W"),
    ("کلگی شارژ شیائومی ۱۲۰ وات", "ACC-MI-120W"),
    ("کابل USB-A به Micro USB", "ACC-CBL-A-MICRO"),
    ("کابل USB-A به USB-C", "ACC-CBL-A-C"),
    ("کابل USB-C به USB-C", "ACC-CBL-C-C"),
    ("کابل USB-A به Lightning", "ACC-CBL-A-LIGHT"),
    ("کابل USB-C به Lightning", "ACC-CBL-C-LIGHT"),
    ("کابل OTG تایپ C", "ACC-OTG-C"),
    ("کابل OTG میکرو USB", "ACC-OTG-MICRO"),
    ("کابل AUX", "ACC-CBL-AUX"),
    ("هندزفری سیمی جک ۳.۵", "ACC-EAR-35"),
    ("هندزفری سیمی تایپ C", "ACC-EAR-C"),
    ("هندزفری سیمی Lightning", "ACC-EAR-LIGHT"),
    ("ایرپاد و هندزفری TWS", "ACC-TWS"),
    ("Apple AirPods 2", "ACC-AIRPODS-2"),
    ("Apple AirPods 3", "ACC-AIRPODS-3"),
    ("Apple AirPods Pro", "ACC-AIRPODS-PRO"),
    ("Apple AirPods Pro 2", "ACC-AIRPODS-PRO2"),
    ("کیس شارژ ایرپاد", "ACC-AIRPODS-CASE"),
    ("کاور محافظ ایرپاد", "ACC-AIRPODS-COVER"),
    ("پاوربانک", "ACC-POWERBANK"),
    ("شارژر بی‌سیم", "ACC-WIRELESS-CHG"),
    ("شارژر مگ‌سیف", "ACC-MAGSAFE"),
    ("شارژر فندکی خودرو", "ACC-CAR-CHG"),
    ("هولدر موبایل", "ACC-HOLDER"),
    ("اسپیکر بلوتوث", "ACC-BT-SPEAKER"),
    ("ساعت و مچ‌بند هوشمند", "ACC-SMARTWATCH"),
    ("کارت حافظه", "ACC-MEMORY"),
    ("فلش OTG", "ACC-FLASH-OTG"),
    ("تبدیل Lightning به جک ۳.۵", "ACC-ADP-LIGHT-35"),
    ("تبدیل USB-C به جک ۳.۵", "ACC-ADP-C-35"),
    ("تبدیل USB-A به USB-C", "ACC-ADP-A-C"),
    ("محافظ صفحه نمایش", "ACC-GLASS"),
    ("قاب و کاور موبایل", "ACC-COVER"),
]


def normalize(value):
    value = unicodedata.normalize("NFKC", str(value or "")).translate(
        str.maketrans({"ي": "ی", "ك": "ک", "ة": "ه", "‌": " "})
    )
    value = re.sub(r"[^\w\u0600-\u06ff+.-]+", " ", value.casefold(), flags=re.UNICODE)
    return " ".join(value.split())


def seed_accessories(apps, schema_editor):
    Item = apps.get_model("saas", "PlatformCatalogItem")
    category, _ = Item.objects.get_or_create(
        item_type="part_category",
        name=CATEGORY,
        category="",
        parent_name="",
        defaults={
            "canonical_id": uuid.uuid4(),
            "canonical_key": "part_category:mobile_accessories",
            "normalized_name": normalize(CATEGORY),
            "code": "mobile-accessories",
            "description": "دسته استاندارد لوازم جانبی قابل خرید، فروش و نگهداری در انبار",
            "sort_order": 90,
            "is_active": True,
        },
    )
    for order, (name, code) in enumerate(PARTS, start=1):
        normalized = normalize(name)
        Item.objects.update_or_create(
            item_type="part_item",
            name=name,
            category=CATEGORY,
            parent_name="",
            defaults={
                "canonical_id": uuid.uuid4(),
                "canonical_key": f"part_item:mobile_accessories:{slugify(normalized, allow_unicode=True)}"[:240],
                "normalized_name": normalized,
                # Part categories live in ``category``. ``parent_name`` is reserved
                # for an optional device brand and must stay blank for universal
                # accessories so every brand/model can select them.
                "code": code,
                "parent_id": category.pk,
                "description": "لوازم جانبی موبایل",
                "sort_order": order,
                "is_active": True,
            },
        )


def unseed_accessories(apps, schema_editor):
    Item = apps.get_model("saas", "PlatformCatalogItem")
    Item.objects.filter(item_type="part_item", code__in=[code for _, code in PARTS]).delete()


class Migration(migrations.Migration):
    dependencies = [("saas", "0055_backfill_canonical_catalog")]
    operations = [migrations.RunPython(seed_accessories, unseed_accessories)]
