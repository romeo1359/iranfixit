import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("saas", "0038_ad_workshop_directory"),
    ]

    operations = [
        migrations.CreateModel(
            name="AuctionValuationAssignment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("auction_public_id", models.UUIDField(db_index=True)),
                ("auction_schema_name", models.CharField(db_index=True, max_length=63)),
                ("city_match", models.BooleanField(default=False)),
                ("device_snapshot", models.JSONField(blank=True, default=dict)),
                ("status", models.CharField(choices=[("pending", "در انتظار قیمت‌گذاری"), ("responded", "قیمت‌گذاری شد"), ("expired", "منقضی شد"), ("cancelled", "لغو شد")], db_index=True, default="pending", max_length=20)),
                ("quoted_price", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("condition_note", models.TextField(blank=True)),
                ("responded_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("assigned_organization", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="auction_valuation_assignments", to="saas.organization")),
                ("responded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="auction_valuation_responses", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "ارجاع کارشناسی مزایده",
                "verbose_name_plural": "ارجاع‌های کارشناسی مزایده",
                "ordering": ["-created_at"],
            },
        ),
        migrations.AddConstraint(
            model_name="auctionvaluationassignment",
            constraint=models.UniqueConstraint(fields=("auction_schema_name", "auction_public_id", "assigned_organization"), name="unique_auction_valuation_assignment"),
        ),
        migrations.AddIndex(
            model_name="auctionvaluationassignment",
            index=models.Index(fields=["assigned_organization", "status", "-created_at"], name="saas_aucti_assigne_7d7d62_idx"),
        ),
    ]
