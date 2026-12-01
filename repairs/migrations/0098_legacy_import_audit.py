from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0097_sms_template_control_policy"),
        ("saas", "0057_platform_site_status_setting"),
    ]

    operations = [
        migrations.CreateModel(
            name="LegacyImportRun",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source_system", models.CharField(db_index=True, max_length=60)),
                ("source_sha256", models.CharField(db_index=True, max_length=64)),
                ("rules_version", models.CharField(blank=True, max_length=30)),
                ("status", models.CharField(choices=[("running", "در حال اجرا"), ("completed", "تکمیل شده"), ("failed", "ناموفق")], default="running", max_length=20)),
                ("report", models.JSONField(blank=True, default=dict)),
                ("started_at", models.DateTimeField(auto_now_add=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="legacy_import_runs", to="saas.organization")),
            ],
            options={"ordering": ["-started_at", "-id"]},
        ),
        migrations.CreateModel(
            name="LegacyImportMapping",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source_system", models.CharField(max_length=60)),
                ("entity_type", models.CharField(max_length=40)),
                ("legacy_key", models.CharField(max_length=160)),
                ("target_app", models.CharField(max_length=50)),
                ("target_model", models.CharField(max_length=80)),
                ("target_pk", models.CharField(max_length=80)),
                ("source_fingerprint", models.CharField(blank=True, max_length=64)),
                ("needs_review", models.BooleanField(db_index=True, default=False)),
                ("review_reason", models.TextField(blank=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="legacy_import_mappings", to="saas.organization")),
            ],
            options={"ordering": ["entity_type", "legacy_key"]},
        ),
        migrations.CreateModel(
            name="LegacyImportReview",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source_system", models.CharField(max_length=60)),
                ("entity_type", models.CharField(max_length=40)),
                ("legacy_key", models.CharField(max_length=160)),
                ("rule_code", models.CharField(max_length=80)),
                ("severity", models.CharField(default="review", max_length=20)),
                ("detail", models.TextField(blank=True)),
                ("resolved", models.BooleanField(db_index=True, default=False)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="legacy_import_reviews", to="saas.organization")),
            ],
            options={"ordering": ["resolved", "-created_at", "id"]},
        ),
        migrations.AddConstraint(
            model_name="legacyimportmapping",
            constraint=models.UniqueConstraint(fields=("organization", "source_system", "entity_type", "legacy_key"), name="legacy_map_source_entity_key_unique"),
        ),
        migrations.AddConstraint(
            model_name="legacyimportreview",
            constraint=models.UniqueConstraint(fields=("organization", "source_system", "entity_type", "legacy_key", "rule_code"), name="legacy_review_source_rule_unique"),
        ),
        migrations.AddIndex(
            model_name="legacyimportrun",
            index=models.Index(fields=["organization", "source_system", "source_sha256"], name="legacy_run_source_idx"),
        ),
        migrations.AddIndex(
            model_name="legacyimportmapping",
            index=models.Index(fields=["organization", "source_system", "entity_type"], name="legacy_map_entity_idx"),
        ),
        migrations.AddIndex(
            model_name="legacyimportmapping",
            index=models.Index(fields=["target_app", "target_model", "target_pk"], name="legacy_map_target_idx"),
        ),
        migrations.AddIndex(
            model_name="legacyimportreview",
            index=models.Index(fields=["organization", "source_system", "resolved"], name="legacy_review_open_idx"),
        ),
    ]
