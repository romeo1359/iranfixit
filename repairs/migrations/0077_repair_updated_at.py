from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0076_auction_imei_valuation_and_inventory_imei"),
    ]

    operations = [
        migrations.AddField(
            model_name="repair",
            name="updated_at",
            field=models.DateTimeField(
                auto_now=True,
                db_index=True,
                default=django.utils.timezone.now,
            ),
            preserve_default=False,
        ),
    ]
