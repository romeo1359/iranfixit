import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0083_customer_request_postpaid_pickup_fee"),
        ("saas", "0044_platform_trust_badge"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="WarrantyRenewal",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("previous_end_date", models.DateField()),
                ("new_end_date", models.DateField()),
                ("extension_days", models.PositiveIntegerField()),
                ("note", models.CharField(blank=True, max_length=300)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="warranty_renewals", to=settings.AUTH_USER_MODEL)),
                ("organization", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="%(app_label)s_%(class)s_records", to="saas.organization")),
                ("warranty", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="renewals", to="repairs.repairwarranty")),
            ],
            options={"verbose_name": "تمدید گارانتی", "verbose_name_plural": "تمدیدهای گارانتی", "ordering": ["-created_at"]},
        ),
    ]
