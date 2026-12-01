from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0028_seed_panel_roles"),
    ]

    operations = [
        migrations.CreateModel(
            name="AuctionBid",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("bidder_name", models.CharField(max_length=160)),
                ("bidder_phone", models.CharField(max_length=30)),
                ("amount", models.DecimalField(decimal_places=2, max_digits=14)),
                ("note", models.CharField(blank=True, max_length=260)),
                ("ip_address", models.GenericIPAddressField(blank=True, null=True)),
                ("user_agent", models.CharField(blank=True, max_length=260)),
                ("is_accepted", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("auction", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="bids", to="repairs.auctionitem")),
            ],
            options={
                "verbose_name": "پیشنهاد مزایده",
                "verbose_name_plural": "پیشنهادهای مزایده",
                "ordering": ["-amount", "-created_at"],
            },
        ),
        migrations.AddIndex(
            model_name="auctionbid",
            index=models.Index(fields=["auction", "-amount"], name="repairs_auc_auction_fb1cfc_idx"),
        ),
        migrations.AddIndex(
            model_name="auctionbid",
            index=models.Index(fields=["bidder_phone", "-created_at"], name="repairs_auc_bidder__e817ec_idx"),
        ),
    ]
