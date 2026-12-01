import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
import django.utils.timezone
import uuid


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("repairs", "0080_auction_expert_price_and_source"),
        ("saas", "0041_auction_valuation_quality_score"),
    ]

    operations = [
        migrations.AddField(
            model_name="auctionitem",
            name="seller_province",
            field=models.CharField(blank=True, db_index=True, max_length=80),
        ),
        migrations.AlterField(
            model_name="auctionitem",
            name="seller_city",
            field=models.CharField(blank=True, db_index=True, max_length=80),
        ),
        migrations.AddField(
            model_name="auctionitem",
            name="view_count",
            field=models.PositiveIntegerField(db_index=True, default=0),
        ),
        migrations.AddField(
            model_name="auctionitem",
            name="published_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="auctionitem",
            name="ended_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.CreateModel(
            name="AuctionView",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("fingerprint_hash", models.CharField(db_index=True, max_length=64)),
                ("province", models.CharField(blank=True, db_index=True, max_length=80)),
                ("city", models.CharField(blank=True, db_index=True, max_length=80)),
                ("viewed_on", models.DateField(db_index=True, default=django.utils.timezone.localdate)),
                ("viewed_at", models.DateTimeField(auto_now_add=True)),
                ("auction", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="views", to="repairs.auctionitem")),
                ("organization", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="repairs_auctionview_rows", to="saas.organization")),
                ("viewer_user", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="auction_views", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "بازدید مزایده",
                "verbose_name_plural": "بازدیدهای مزایده",
                "ordering": ["-viewed_at"],
            },
        ),
        migrations.CreateModel(
            name="AuctionBuyerInquiry",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.UUIDField(db_index=True, default=uuid.uuid4, editable=False, unique=True)),
                ("buyer_name", models.CharField(max_length=160)),
                ("buyer_phone", models.CharField(max_length=20)),
                ("message", models.CharField(blank=True, max_length=500)),
                ("status", models.CharField(choices=[("pending", "در انتظار پاسخ فروشنده"), ("approved", "ارتباط تأیید شد"), ("rejected", "رد شد"), ("closed", "بسته شد")], db_index=True, default="pending", max_length=20)),
                ("seller_response", models.CharField(blank=True, max_length=500)),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("auction", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="buyer_inquiries", to="repairs.auctionitem")),
                ("buyer_user", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="auction_inquiries", to=settings.AUTH_USER_MODEL)),
                ("organization", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="repairs_auctionbuyerinquiry_rows", to="saas.organization")),
            ],
            options={
                "verbose_name": "درخواست ارتباط خریدار مزایده",
                "verbose_name_plural": "درخواست‌های ارتباط خریداران مزایده",
                "ordering": ["-created_at"],
            },
        ),
        migrations.AddConstraint(
            model_name="auctionview",
            constraint=models.UniqueConstraint(fields=("auction", "fingerprint_hash", "viewed_on"), name="unique_auction_view_per_day"),
        ),
        migrations.AddIndex(
            model_name="auctionview",
            index=models.Index(fields=["auction", "viewed_at"], name="repairs_auc_auction_71bb26_idx"),
        ),
        migrations.AddIndex(
            model_name="auctionview",
            index=models.Index(fields=["province", "city", "viewed_at"], name="repairs_auc_provinc_42e533_idx"),
        ),
        migrations.AddConstraint(
            model_name="auctionbuyerinquiry",
            constraint=models.UniqueConstraint(condition=models.Q(status__in=["pending", "approved"]), fields=("auction", "buyer_user"), name="one_open_auction_inquiry_per_buyer"),
        ),
        migrations.AddIndex(
            model_name="auctionbuyerinquiry",
            index=models.Index(fields=["auction", "status", "created_at"], name="repairs_auc_auction_9b7e8d_idx"),
        ),
    ]
