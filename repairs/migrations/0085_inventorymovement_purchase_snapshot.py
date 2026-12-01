from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0084_warranty_renewal"),
    ]

    operations = [
        migrations.AddField(
            model_name="inventorymovement",
            name="product_name",
            field=models.CharField(blank=True, max_length=180),
        ),
        migrations.AddField(
            model_name="inventorymovement",
            name="parent_brand",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="inventorymovement",
            name="parent_model",
            field=models.CharField(blank=True, max_length=180),
        ),
        migrations.AddField(
            model_name="inventorymovement",
            name="parent_category",
            field=models.CharField(blank=True, max_length=160),
        ),
        migrations.AddField(
            model_name="inventorymovement",
            name="parent_part",
            field=models.CharField(blank=True, max_length=180),
        ),
    ]
