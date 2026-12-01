from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("saas", "0078_workshopoutsourcejob_target_repair_tenant_unique"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="platformfeaturesetting",
            name="part_market_fee_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="platformfeaturesetting",
            name="part_market_fee_toman",
            field=models.DecimalField(decimal_places=0, default=0, max_digits=14),
        ),
        migrations.CreateModel(
            name="PartMarketFeeDebit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source_schema_name", models.CharField(db_index=True, max_length=63)),
                ("part_request_id", models.PositiveBigIntegerField()),
                ("part_offer_id", models.PositiveBigIntegerField()),
                ("idempotency_key", models.CharField(max_length=140, unique=True)),
                ("amount_toman", models.DecimalField(decimal_places=0, max_digits=14)),
                ("balance_before_toman", models.DecimalField(decimal_places=2, max_digits=14)),
                ("balance_after_toman", models.DecimalField(decimal_places=2, max_digits=14)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("charged_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="part_market_fee_debits", to=settings.AUTH_USER_MODEL)),
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="part_market_fee_debits", to="saas.organization")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddConstraint(
            model_name="partmarketfeedebit",
            constraint=models.UniqueConstraint(fields=("source_schema_name", "part_request_id"), name="saas_part_market_req_fee_once"),
        ),
        migrations.AddIndex(
            model_name="partmarketfeedebit",
            index=models.Index(fields=["organization", "-created_at"], name="saas_pm_fee_org_date_idx"),
        ),
    ]
