from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0087_inventoryreturn_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="inventorymovement",
            name="stock_before",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name="inventorymovement",
            name="stock_after",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name="inventorymovement",
            name="created_by",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="created_inventory_movements", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name="inventorymovement",
            name="reference",
            field=models.CharField(blank=True, db_index=True, max_length=120),
        ),
        migrations.AddConstraint(model_name="inventorypart", constraint=models.CheckConstraint(condition=models.Q(quantity__gte=0), name="inventory_part_quantity_nonnegative")),
        migrations.AddConstraint(model_name="inventorypart", constraint=models.CheckConstraint(condition=models.Q(min_stock__gte=0), name="inventory_part_min_stock_nonnegative")),
        migrations.AddConstraint(model_name="inventorypart", constraint=models.CheckConstraint(condition=models.Q(avg_buy_price__gte=0), name="inventory_part_buy_price_nonnegative")),
        migrations.AddConstraint(model_name="inventorypart", constraint=models.CheckConstraint(condition=models.Q(sale_price__gte=0), name="inventory_part_sale_price_nonnegative")),
        migrations.AddConstraint(model_name="inventorymovement", constraint=models.CheckConstraint(condition=models.Q(quantity__gt=0), name="inventory_movement_quantity_positive")),
        migrations.AddConstraint(model_name="inventorymovement", constraint=models.CheckConstraint(condition=models.Q(stock_before__isnull=True) | models.Q(stock_before__gte=0), name="inventory_movement_before_nonnegative")),
        migrations.AddConstraint(model_name="inventorymovement", constraint=models.CheckConstraint(condition=models.Q(stock_after__isnull=True) | models.Q(stock_after__gte=0), name="inventory_movement_after_nonnegative")),
    ]
