from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0118_optional_notification_repair"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="inventorypart",
            name="inventory_unique_org_master_item",
        ),
        migrations.AddConstraint(
            model_name="inventorypart",
            constraint=models.UniqueConstraint(
                fields=(
                    "organization",
                    "master_item",
                    "selected_device_brand",
                    "selected_device_model",
                    "selected_color",
                    "legacy_quality",
                ),
                condition=models.Q(("master_item__isnull", False)),
                name="invpart_org_master_var_uniq",
            ),
        ),
    ]
