from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0015_global_gateway_settings_cleanup"),
        ("saas", "0027_platform_ad_image_and_test_plan"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="FiscalYear",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=80)),
                ("start_date", models.DateField(db_index=True)),
                ("end_date", models.DateField(db_index=True)),
                ("status", models.CharField(choices=[("open", "باز"), ("closed", "بسته‌شده")], db_index=True, default="open", max_length=20)),
                ("opening_snapshot", models.JSONField(blank=True, default=dict)),
                ("closing_snapshot", models.JSONField(blank=True, default=dict)),
                ("closing_note", models.TextField(blank=True)),
                ("closed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("closed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="closed_fiscal_years", to=settings.AUTH_USER_MODEL)),
                ("opened_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="opened_fiscal_years", to=settings.AUTH_USER_MODEL)),
                ("organization", models.ForeignKey(blank=True, db_index=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="billing_fiscalyear_records", to="saas.organization")),
            ],
            options={"ordering": ["-start_date", "-id"], "verbose_name": "سال مالی", "verbose_name_plural": "سال‌های مالی"},
        ),
        migrations.AddConstraint(model_name="fiscalyear", constraint=models.UniqueConstraint(fields=("organization", "start_date"), name="billing_org_fiscal_start_unique")),
        migrations.AddConstraint(model_name="fiscalyear", constraint=models.CheckConstraint(condition=models.Q(end_date__gte=models.F("start_date")), name="billing_fiscal_end_after_start")),
        migrations.AddField(model_name="financialtransaction", name="transaction_date", field=models.DateField(db_index=True, default=django.utils.timezone.localdate)),
        migrations.AddField(model_name="financialtransaction", name="fiscal_year", field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="transactions", to="billing.fiscalyear")),
    ]
