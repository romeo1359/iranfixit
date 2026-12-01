from django.db import migrations, models


def seed_device_types(apps, schema_editor):
    Item = apps.get_model("saas", "PlatformCatalogItem")
    for order, name in enumerate(("گوشی", "تبلت", "گجت"), start=1):
        Item.objects.get_or_create(
            item_type="device_type",
            name=name,
            category="",
            parent_name="",
            defaults={"sort_order": order, "is_active": True},
        )
    # Normalize the old public label without deleting historical catalog rows.
    Item.objects.filter(item_type="device_model", category="موبایل").update(category="گوشی")
    Item.objects.filter(item_type="part_category", category="موبایل").update(category="گوشی")
    Item.objects.filter(item_type="device_type", name="موبایل").update(is_active=False)
    # SonyTel's historical central model list is phone-centric; blank historical
    # models become phone by default and can be reclassified explicitly by admin.
    Item.objects.filter(item_type="device_model", category="").update(category="گوشی")


class Migration(migrations.Migration):
    dependencies = [("saas", "0065_subscriptionrenewalreminder")]
    operations = [
        migrations.AlterField(
            model_name="platformcatalogitem",
            name="item_type",
            field=models.CharField(choices=[
                ("device_type", "نوع دستگاه"),
                ("device_brand", "برند دستگاه"),
                ("device_model", "مدل دستگاه"),
                ("customer_issue", "لیست عیوب"),
                ("accessory", "لیست لوازم جانبی"),
                ("device_color", "لیست رنگ‌ها"),
                ("part_category", "دسته قطعات"),
                ("part_item", "قطعات قابل انتخاب"),
                ("part_quality", "کیفیت قطعه"),
                ("part_feature", "ویژگی فیزیکی قطعه"),
            ], db_index=True, max_length=30),
        ),
        migrations.RunPython(seed_device_types, migrations.RunPython.noop),
    ]
