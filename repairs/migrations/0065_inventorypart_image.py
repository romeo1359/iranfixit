from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0064_sms_delivery_cost_audit"),
    ]

    operations = [
        migrations.AddField(
            model_name="inventorypart",
            name="part_image",
            field=models.ImageField(blank=True, null=True, upload_to="inventory/parts/%Y/%m/"),
        ),
    ]
