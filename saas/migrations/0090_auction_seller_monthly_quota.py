from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0089_mobile_api_sessions")]

    operations = [
        migrations.CreateModel(
            name="AuctionSellerMonthlyQuota",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("identity_hash", models.CharField(max_length=64)),
                ("jalali_year", models.PositiveSmallIntegerField()),
                ("jalali_month", models.PositiveSmallIntegerField()),
                ("auction_schema_name", models.CharField(max_length=63)),
                ("auction_public_id", models.UUIDField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "ordering": ["-created_at"],
                "verbose_name": "سهمیه ماهانه آگهی مزایده",
                "verbose_name_plural": "سهمیه‌های ماهانه آگهی مزایده",
            },
        ),
        migrations.AddConstraint(
            model_name="auctionsellermonthlyquota",
            constraint=models.UniqueConstraint(
                fields=("identity_hash", "jalali_year", "jalali_month"),
                name="saas_auction_seller_month_uniq",
            ),
        ),
    ]
