from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0072_theft_payment_reconciliation"),
        ("saas", "0037_platform_branding_logo"),
    ]

    operations = [
        migrations.AddField(model_name="auctionitem", name="device_condition", field=models.CharField(choices=[("new", "نو"), ("used", "دست دوم")], default="used", max_length=20)),
        migrations.AddField(model_name="auctionitem", name="power_status", field=models.CharField(choices=[("on", "روشن"), ("off", "خاموش")], default="on", max_length=20)),
        migrations.AddField(model_name="auctionitem", name="color", field=models.CharField(blank=True, max_length=40)),
        migrations.AddField(model_name="auctionitem", name="storage_capacity", field=models.CharField(blank=True, max_length=30)),
        migrations.AddField(model_name="auctionitem", name="ram_capacity", field=models.CharField(blank=True, max_length=30)),
        migrations.AddField(model_name="auctionitem", name="battery_health", field=models.PositiveSmallIntegerField(blank=True, null=True)),
        migrations.AddField(model_name="auctionitem", name="screen_status", field=models.CharField(blank=True, max_length=40)),
        migrations.AddField(model_name="auctionitem", name="lock_status", field=models.CharField(blank=True, max_length=30)),
        migrations.AddField(model_name="auctionitem", name="offline_condition", field=models.CharField(blank=True, choices=[("needs_repair", "نیاز به تعمیر"), ("not_repairable", "قابل تعمیر نیست")], max_length=30)),
        migrations.AddField(model_name="auctionitem", name="issue_type", field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name="auctionitem", name="required_parts", field=models.CharField(blank=True, max_length=260)),
        migrations.AddField(model_name="auctionitem", name="issue_description", field=models.TextField(blank=True)),
        migrations.AddField(model_name="auctionitem", name="unrepaired_defect", field=models.CharField(blank=True, max_length=260)),
        migrations.AddField(model_name="auctionitem", name="expert_price", field=models.DecimalField(decimal_places=2, default=0, max_digits=14)),
        migrations.AddField(model_name="auctionitem", name="warranty_status", field=models.CharField(choices=[("has", "دارد"), ("none", "ندارد"), ("expired", "منقضی شده")], default="none", max_length=20)),
        migrations.AddField(model_name="auctionitem", name="sim_count", field=models.CharField(choices=[("single", "تک سیم"), ("dual", "دو سیم")], default="dual", max_length=20)),
        migrations.AddField(model_name="auctionitem", name="box_contents", field=models.JSONField(blank=True, default=list)),
        migrations.AddField(model_name="auctionitem", name="starts_at", field=models.DateTimeField(blank=True, db_index=True, null=True)),
        migrations.AddField(model_name="auctionitem", name="ends_at", field=models.DateTimeField(blank=True, db_index=True, null=True)),
        migrations.CreateModel(
            name="AuctionImage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("image", models.ImageField(upload_to="auctions/items/%Y/%m/")),
                ("caption", models.CharField(blank=True, max_length=160)),
                ("sort_order", models.PositiveSmallIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("auction", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="images", to="repairs.auctionitem")),
                ("organization", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="repairs_auctionimage_rows", to="saas.organization")),
            ],
            options={"verbose_name": "تصویر مزایده", "verbose_name_plural": "تصاویر مزایده", "ordering": ["sort_order", "id"]},
        ),
        migrations.AddConstraint(model_name="auctionimage", constraint=models.UniqueConstraint(fields=("auction", "sort_order"), name="auction_image_unique_sort")),
    ]
