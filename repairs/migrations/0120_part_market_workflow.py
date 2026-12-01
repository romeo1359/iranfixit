from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0119_inventorypart_variant_uniqueness"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="partoffer",
            name="price_valid_until",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="partoffer",
            name="payment_status",
            field=models.CharField(choices=[("unpaid", "Not paid"), ("reported", "Payment reported"), ("confirmed", "Payment confirmed")], db_index=True, default="unpaid", max_length=16),
        ),
        migrations.AddField(
            model_name="partoffer",
            name="payment_amount_toman",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=14),
        ),
        migrations.AddField(
            model_name="partoffer",
            name="payment_method",
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.AddField(
            model_name="partoffer",
            name="payment_reference",
            field=models.CharField(blank=True, max_length=100),
        ),
        migrations.AddField(
            model_name="partoffer",
            name="payment_registered_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="partoffer",
            name="payment_registered_by",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="registered_part_market_payments", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name="partoffer",
            name="payment_confirmed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="partoffer",
            name="payment_confirmed_by",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="confirmed_part_market_payments", to=settings.AUTH_USER_MODEL),
        ),
    ]
