from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0123_online_repair_selection_flow")]
    operations = [
        migrations.AddField(model_name="auctionitem", name="sale_purpose", field=models.CharField(choices=[("for_use", "فروش برای استفاده"), ("for_parts", "فروش برای قطعات")], db_index=True, default="for_use", max_length=20)),
        migrations.AddField(model_name="auctionitem", name="hamta_transfer_confirmed", field=models.BooleanField(default=False)),
        migrations.AddIndex(model_name="auctionitem", index=models.Index(fields=["seller_identity_hash", "created_at"], name="auction_seller_month_idx")),
    ]
