# Generated for inventory, parts, auction UX and CTA workflow.
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0021_repair_password_attachment"),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryCategory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=140, unique=True)),
                ("icon", models.CharField(default="package", max_length=50)),
                ("description", models.CharField(blank=True, max_length=240)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"verbose_name": "دسته قطعه", "verbose_name_plural": "دسته‌های قطعات", "ordering": ["title"]},
        ),
        migrations.CreateModel(
            name="InventoryPart",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("sku", models.CharField(blank=True, db_index=True, max_length=80)),
                ("name", models.CharField(max_length=180)),
                ("compatible_brands", models.CharField(blank=True, max_length=240)),
                ("compatible_models", models.CharField(blank=True, max_length=260)),
                ("quality", models.CharField(choices=[("original", "اصلی"), ("high_copy", "های‌کپی"), ("copy", "کپی"), ("used", "استوک"), ("other", "سایر")], default="other", max_length=20)),
                ("location", models.CharField(blank=True, max_length=120)),
                ("quantity", models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                ("min_stock", models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                ("avg_buy_price", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("sale_price", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("is_active", models.BooleanField(default=True)),
                ("note", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("category", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="parts", to="repairs.inventorycategory")),
                ("seller", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="inventory_parts", to="repairs.partseller")),
            ],
            options={"verbose_name": "قطعه انبار", "verbose_name_plural": "قطعات انبار", "ordering": ["name", "quality"]},
        ),
        migrations.CreateModel(
            name="InventoryMovement",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(choices=[("in", "ورود به انبار"), ("out", "خروج از انبار"), ("use", "مصرف برای تعمیر"), ("return", "برگشت به انبار"), ("adjust", "اصلاح موجودی")], max_length=20)),
                ("quantity", models.DecimalField(decimal_places=2, max_digits=12)),
                ("unit_price", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("note", models.CharField(blank=True, max_length=260)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("part", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="movements", to="repairs.inventorypart")),
                ("repair", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="inventory_movements", to="repairs.repair")),
            ],
            options={"verbose_name": "گردش قطعه", "verbose_name_plural": "گردش قطعات", "ordering": ["-created_at"]},
        ),
        migrations.AddField(
            model_name="auctionitem",
            name="source_type",
            field=models.CharField(choices=[("device", "دستگاه"), ("part", "قطعه"), ("accessory", "لوازم جانبی"), ("other", "سایر")], default="device", max_length=20),
        ),
        migrations.AddField(
            model_name="auctionitem",
            name="min_increment",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=12),
        ),
        migrations.AddField(
            model_name="auctionitem",
            name="winner_name",
            field=models.CharField(blank=True, max_length=160),
        ),
        migrations.AddField(
            model_name="auctionitem",
            name="winner_phone",
            field=models.CharField(blank=True, max_length=30),
        ),
        migrations.AddField(
            model_name="auctionitem",
            name="settlement_note",
            field=models.CharField(blank=True, max_length=260),
        ),
    ]
