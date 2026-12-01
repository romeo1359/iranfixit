from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("saas", "0044_platform_trust_badge"),
    ]

    operations = [
        migrations.CreateModel(
            name="PlatformTacIdentity",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("tac", models.CharField(db_index=True, max_length=8, unique=True)),
                ("sample_imei", models.CharField(blank=True, db_index=True, max_length=15)),
                ("technical_model", models.CharField(blank=True, max_length=180)),
                ("source", models.CharField(choices=[("external", "Alpha IMEICheck API"), ("manual", "تایید دستی سوپرادمین"), ("catalog", "مخزن مرکزی"), ("history", "سابقه پذیرش"), ("pending_review", "در انتظار بررسی")], db_index=True, default="history", max_length=20)),
                ("lookup_count", models.PositiveIntegerField(default=0)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("last_seen_at", models.DateTimeField(auto_now=True)),
                ("model_item", models.ForeignKey(limit_choices_to={"item_type": "device_model"}, on_delete=django.db.models.deletion.PROTECT, related_name="tac_identities", to="saas.platformcatalogitem")),
            ],
            options={"verbose_name": "شناسه TAC مرکزی", "verbose_name_plural": "بانک TAC مرکزی", "ordering": ["-last_seen_at", "tac"]},
        ),
        migrations.CreateModel(
            name="PlatformImeiIdentity",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("imei", models.CharField(db_index=True, max_length=15, unique=True)),
                ("source", models.CharField(choices=[("external", "Alpha IMEICheck API"), ("manual", "تایید دستی سوپرادمین"), ("catalog", "مخزن مرکزی"), ("history", "سابقه پذیرش"), ("pending_review", "در انتظار بررسی")], db_index=True, default="history", max_length=20)),
                ("lookup_count", models.PositiveIntegerField(default=0)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("last_seen_at", models.DateTimeField(auto_now=True)),
                ("last_organization", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="observed_platform_imeis", to="saas.organization")),
                ("model_item", models.ForeignKey(limit_choices_to={"item_type": "device_model"}, on_delete=django.db.models.deletion.PROTECT, related_name="imei_identities", to="saas.platformcatalogitem")),
                ("tac", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="imei_identities", to="saas.platformtacidentity")),
            ],
            options={"verbose_name": "شناسه IMEI مرکزی", "verbose_name_plural": "بانک IMEI مرکزی", "ordering": ["-last_seen_at", "imei"]},
        ),
    ]
