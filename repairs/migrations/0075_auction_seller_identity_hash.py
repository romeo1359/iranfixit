from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0074_seed_card_transfer_sms")]
    operations = [
        migrations.AddField(
            model_name="auctionitem",
            name="seller_identity_hash",
            field=models.CharField(blank=True, db_index=True, max_length=64),
        ),
    ]
