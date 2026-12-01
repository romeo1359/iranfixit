# Generated for inventory-to-repair integration and color variants.
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0022_inventory_auction_cta"),
    ]

    operations = [
        migrations.AddField(
            model_name="inventorycategory",
            name="updated_at",
            field=models.DateTimeField(auto_now=True),
        ),
        migrations.AddField(
            model_name="inventorypart",
            name="has_color_variant",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="inventorypart",
            name="color_options",
            field=models.CharField(blank=True, max_length=160),
        ),
        migrations.AddField(
            model_name="repairissuecost",
            name="inventory_part",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="repair_issue_costs", to="repairs.inventorypart"),
        ),
        migrations.AddField(
            model_name="repairissuecost",
            name="inventory_quantity",
            field=models.DecimalField(decimal_places=2, default=1, max_digits=12),
        ),
        migrations.AddField(
            model_name="repairissuecost",
            name="part_color",
            field=models.CharField(blank=True, max_length=80),
        ),
    ]
