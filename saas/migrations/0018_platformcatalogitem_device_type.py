from django.db import migrations, models


def seed_device_types(apps, schema_editor):
    PlatformCatalogItem = apps.get_model("saas", "PlatformCatalogItem")
    for order, name in enumerate(["موبایل", "تبلت", "لپ‌تاپ"], start=10):
        PlatformCatalogItem.objects.get_or_create(
            item_type="device_type",
            name=name,
            category="",
            parent_name="",
            defaults={"sort_order": order, "is_active": True},
        )


class Migration(migrations.Migration):

    dependencies = [
        ("saas", "0017_platformadvertisementclick"),
    ]

    operations = [
        migrations.AlterField(
            model_name="platformcatalogitem",
            name="item_type",
            field=models.CharField(choices=[("device_type", "نوع دستگاه"), ("device_brand", "IMEI، برند و مدل / برند گوشی"), ("device_model", "مدل گوشی"), ("customer_issue", "لیست عیوب"), ("accessory", "لیست لوازم جانبی"), ("device_color", "لیست رنگ‌ها"), ("part_category", "دسته قطعات"), ("part_item", "لیست قطعات"), ("part_quality", "کیفیت قطعه"), ("part_feature", "ویژگی فیزیکی قطعه")], db_index=True, max_length=30),
        ),
        migrations.RunPython(seed_device_types, migrations.RunPython.noop),
    ]
