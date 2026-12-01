import uuid
from django.db import migrations, models


def populate_public_ids(apps, schema_editor):
    AuctionItem = apps.get_model("repairs", "AuctionItem")
    for item in AuctionItem.objects.filter(public_id__isnull=True).only("pk").iterator(chunk_size=500):
        item.public_id = uuid.uuid4()
        item.save(update_fields=["public_id"])


class Migration(migrations.Migration):
    dependencies = [("repairs", "0075_auction_seller_identity_hash")]

    operations = [
        migrations.AlterField(
            model_name="otpchallenge",
            name="purpose",
            field=models.CharField(choices=[("register", "ثبت‌نام"), ("password_reset", "بازیابی رمز عبور"), ("theft_report", "تأیید گزارش سرقت"), ("delivery_proxy", "تأیید تحویل به مراجعه‌کننده"), ("auction_seller", "تأیید فروشنده مزایده")], db_index=True, max_length=30),
        ),
        migrations.AddField(
            model_name="inventorypart",
            name="imei",
            field=models.CharField(blank=True, db_index=True, max_length=15),
        ),
        migrations.AddField(
            model_name="auctionitem",
            name="public_id",
            field=models.UUIDField(null=True, editable=False, db_index=True),
        ),
        migrations.RunPython(populate_public_ids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="auctionitem",
            name="public_id",
            field=models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True),
        ),
        migrations.AddField(model_name="auctionitem", name="imei_verified", field=models.BooleanField(default=False, db_index=True)),
        migrations.AddField(model_name="auctionitem", name="imei_source", field=models.CharField(blank=True, max_length=30)),
        migrations.AddField(model_name="auctionitem", name="seller_otp_verified_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="auctionitem", name="sale_bundle", field=models.BooleanField(default=True)),
        migrations.AddField(model_name="auctionitem", name="bundle_contents", field=models.JSONField(blank=True, default=list)),
        migrations.AddField(
            model_name="auctionitem",
            name="valuation_status",
            field=models.CharField(
                choices=[("pending", "در انتظار ارجاع"), ("assigned", "ارجاع‌شده"), ("valued", "کارشناسی‌شده"), ("unavailable", "بدون تعمیرگاه")],
                db_index=True,
                default="pending",
                max_length=20,
            ),
        ),
        migrations.AddField(model_name="auctionitem", name="valuation_count", field=models.PositiveSmallIntegerField(default=0)),
        migrations.AddField(model_name="auctionitem", name="valuation_low", field=models.DecimalField(decimal_places=2, default=0, max_digits=14)),
        migrations.AddField(model_name="auctionitem", name="valuation_high", field=models.DecimalField(decimal_places=2, default=0, max_digits=14)),
        migrations.AddField(model_name="auctionitem", name="valuation_average", field=models.DecimalField(decimal_places=2, default=0, max_digits=14)),
        migrations.AddField(
            model_name="auctionimage",
            name="image_type",
            field=models.CharField(blank=True, choices=[("imei_screen", "نمایش IMEI با کد *#06#"), ("phone_with_box", "گوشی همراه جعبه"), ("box_imei", "برچسب IMEI جعبه")], db_index=True, max_length=30),
        ),
        migrations.AddConstraint(
            model_name="auctionimage",
            constraint=models.UniqueConstraint(condition=models.Q(image_type__gt=""), fields=("auction", "image_type"), name="auction_image_unique_type"),
        ),
    ]
