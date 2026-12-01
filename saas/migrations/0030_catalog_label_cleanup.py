from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0029_web_push_subscription")]

    operations = [
        migrations.AlterField(
            model_name="platformcatalogitem",
            name="item_type",
            field=models.CharField(
                choices=[
                    ("device_type", "نوع دستگاه"),
                    ("device_brand", "برند گوشی"),
                    ("device_model", "مدل گوشی"),
                    ("customer_issue", "لیست عیوب"),
                    ("accessory", "لیست لوازم جانبی"),
                    ("device_color", "لیست رنگ‌ها"),
                    ("part_category", "دسته قطعات"),
                    ("part_item", "قطعات قابل انتخاب"),
                    ("part_quality", "کیفیت قطعه"),
                    ("part_feature", "ویژگی فیزیکی قطعه"),
                ],
                db_index=True,
                max_length=30,
            ),
        ),
    ]
