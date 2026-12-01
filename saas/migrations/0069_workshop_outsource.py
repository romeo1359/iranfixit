from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import uuid


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0068_platform_audit_theft_reward_actions"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="WorkshopOutsourcePartner",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("status", models.CharField(choices=[("pending", "در انتظار پذیرش"), ("active", "فعال"), ("rejected", "رد شده"), ("disabled", "غیرفعال")], db_index=True, default="pending", max_length=20)),
                ("invited_at", models.DateTimeField(auto_now_add=True)),
                ("responded_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("invited_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="workshop_outsource_invitations_sent", to=settings.AUTH_USER_MODEL)),
                ("responded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="workshop_outsource_invitations_answered", to=settings.AUTH_USER_MODEL)),
                ("source_organization", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="outsource_partners_sent", to="saas.organization")),
                ("target_organization", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="outsource_partners_received", to="saas.organization")),
            ],
            options={
                "verbose_name": "تعمیرگاه همکار واسپاری",
                "verbose_name_plural": "تعمیرگاه‌های همکار واسپاری",
                "ordering": ["-updated_at", "-id"],
            },
        ),
        migrations.CreateModel(
            name="WorkshopOutsourceJob",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("source_schema_name", models.CharField(blank=True, max_length=63)),
                ("source_repair_id", models.PositiveBigIntegerField(db_index=True)),
                ("source_repair_code", models.CharField(db_index=True, max_length=40)),
                ("source_issue_cost_id", models.PositiveBigIntegerField(blank=True, null=True)),
                ("customer_name", models.CharField(blank=True, max_length=180)),
                ("customer_phone", models.CharField(blank=True, max_length=20)),
                ("device_brand", models.CharField(blank=True, max_length=100)),
                ("device_model", models.CharField(blank=True, max_length=180)),
                ("device_imei", models.CharField(blank=True, max_length=20)),
                ("reported_issue", models.TextField(blank=True)),
                ("status", models.CharField(choices=[("sent", "ارسال شده"), ("working", "در حال تعمیر در تعمیرگاه همکار"), ("ready", "آماده و قیمت‌گذاری شده"), ("finalized", "تأیید نهایی تعمیرگاه مبدا"), ("cancelled", "لغو شده")], db_index=True, default="sent", max_length=20)),
                ("target_cost_toman", models.DecimalField(decimal_places=2, default=0, max_digits=16)),
                ("source_profit_toman", models.DecimalField(decimal_places=2, default=0, max_digits=16)),
                ("target_note", models.TextField(blank=True)),
                ("source_note", models.TextField(blank=True)),
                ("accepted_at", models.DateTimeField(blank=True, null=True)),
                ("ready_at", models.DateTimeField(blank=True, null=True)),
                ("finalized_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="workshop_outsource_jobs_created", to=settings.AUTH_USER_MODEL)),
                ("source_finalized_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="workshop_outsource_jobs_finalized", to=settings.AUTH_USER_MODEL)),
                ("source_organization", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="outsource_jobs_sent", to="saas.organization")),
                ("target_organization", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="outsource_jobs_received", to="saas.organization")),
                ("target_updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="workshop_outsource_jobs_target_updated", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "واسپاری تعمیر",
                "verbose_name_plural": "واسپاری‌های تعمیر",
                "ordering": ["-updated_at", "-id"],
                "indexes": [
                    models.Index(fields=["target_organization", "status", "updated_at"], name="saas_out_tgt_status_idx"),
                    models.Index(fields=["source_organization", "status", "updated_at"], name="saas_out_src_status_idx"),
                ],
            },
        ),
        migrations.AddConstraint(
            model_name="workshopoutsourcepartner",
            constraint=models.UniqueConstraint(fields=("source_organization", "target_organization"), name="saas_unique_outsource_partner_pair"),
        ),
        migrations.AddConstraint(
            model_name="workshopoutsourcepartner",
            constraint=models.CheckConstraint(condition=~models.Q(source_organization=models.F("target_organization")), name="saas_outsource_partner_not_self"),
        ),
        migrations.AddConstraint(
            model_name="workshopoutsourcejob",
            constraint=models.UniqueConstraint(condition=~models.Q(status="cancelled"), fields=("source_organization", "source_repair_id"), name="saas_one_live_outsource_job_per_repair"),
        ),
        migrations.AddConstraint(
            model_name="workshopoutsourcejob",
            constraint=models.CheckConstraint(condition=~models.Q(source_organization=models.F("target_organization")), name="saas_outsource_job_not_self"),
        ),
    ]
