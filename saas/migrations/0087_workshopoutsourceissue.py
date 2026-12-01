import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0086_platformauditlog_manual_sms_action"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="WorkshopOutsourceIssue",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source_issue_cost_id", models.PositiveBigIntegerField(db_index=True)),
                ("target_issue_cost_id", models.PositiveBigIntegerField(blank=True, db_index=True, null=True)),
                ("title", models.CharField(max_length=200)),
                ("target_result", models.CharField(blank=True, choices=[("", "در انتظار نتیجه"), ("success", "تعمیر موفق"), ("failed", "تعمیر ناموفق"), ("no_action", "بدون اقدام")], db_index=True, default="", max_length=16)),
                ("target_cost_toman", models.DecimalField(decimal_places=2, default=0, max_digits=16)),
                ("target_note", models.TextField(blank=True)),
                ("target_updated_at", models.DateTimeField(blank=True, null=True)),
                ("source_labor_toman", models.DecimalField(decimal_places=2, default=0, max_digits=16)),
                ("source_note", models.TextField(blank=True)),
                ("source_confirmed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("job", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="issue_items", to="saas.workshopoutsourcejob")),
                ("source_confirmed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="workshop_outsource_issues_confirmed", to=settings.AUTH_USER_MODEL)),
                ("target_updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="workshop_outsource_issues_updated", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "عیب واسپاری",
                "verbose_name_plural": "عیب‌های واسپاری",
                "ordering": ["id"],
            },
        ),
        migrations.AddConstraint(
            model_name="workshopoutsourceissue",
            constraint=models.UniqueConstraint(fields=("job", "source_issue_cost_id"), name="saas_out_issue_src_uniq"),
        ),
        migrations.AddIndex(
            model_name="workshopoutsourceissue",
            index=models.Index(fields=["job", "target_result", "id"], name="saas_out_issue_result_idx"),
        ),
        migrations.AlterField(
            model_name="workshopoutsourcejob",
            name="target_result",
            field=models.CharField(blank=True, choices=[("", "ثبت نشده"), ("success", "تعمیر موفق"), ("failed", "تعمیر ناموفق"), ("no_action", "بدون اقدام"), ("partial", "نتیجه ترکیبی برای چند عیب")], default="", max_length=20),
        ),
    ]
