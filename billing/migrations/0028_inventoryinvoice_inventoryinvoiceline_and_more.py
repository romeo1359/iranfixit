import uuid

import billing.models
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0027_petty_cash_and_document_numbers"),
        ("repairs", "0086_theft_payment_renewal"),
        ("saas", "0049_announcements_and_theft_renewal"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryInvoice",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("document_type", models.CharField(choices=[("purchase", "فاکتور خرید انبار"), ("sale", "فاکتور فروش انبار")], db_index=True, max_length=20)),
                ("number", models.CharField(db_index=True, default=billing.models.generate_inventory_invoice_number, max_length=40)),
                ("document_date", models.CharField(blank=True, max_length=20)),
                ("subtotal", models.DecimalField(decimal_places=2, default=0, max_digits=16)),
                ("discount_amount", models.DecimalField(decimal_places=2, default=0, max_digits=16)),
                ("tax_amount", models.DecimalField(decimal_places=2, default=0, max_digits=16)),
                ("total_amount", models.DecimalField(decimal_places=2, default=0, max_digits=16)),
                ("settlement_group", models.UUIDField(db_index=True, default=uuid.uuid4, editable=False)),
                ("description", models.TextField(blank=True)),
                ("terms", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="created_inventory_invoices", to=settings.AUTH_USER_MODEL)),
                ("organization", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="%(app_label)s_%(class)s_records", to="saas.organization")),
                ("party", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="inventory_invoices", to="billing.accountparty")),
            ],
            options={"verbose_name": "فاکتور خرید و فروش انبار", "verbose_name_plural": "فاکتورهای خرید و فروش انبار", "ordering": ["-created_at", "-id"]},
        ),
        migrations.CreateModel(
            name="InventoryInvoiceLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("description", models.CharField(max_length=180)),
                ("material_details", models.CharField(blank=True, max_length=300)),
                ("delivery_date", models.CharField(blank=True, max_length=20)),
                ("quantity", models.DecimalField(decimal_places=2, max_digits=12)),
                ("unit_price", models.DecimalField(decimal_places=2, max_digits=14)),
                ("line_total", models.DecimalField(decimal_places=2, max_digits=16)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("invoice", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="billing.inventoryinvoice")),
                ("organization", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="%(app_label)s_%(class)s_records", to="saas.organization")),
                ("part", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="invoice_lines", to="repairs.inventorypart")),
            ],
            options={"verbose_name": "قلم فاکتور انبار", "verbose_name_plural": "اقلام فاکتور انبار", "ordering": ["id"]},
        ),
        migrations.AddField(
            model_name="financialtransaction",
            name="inventory_invoice",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="transactions", to="billing.inventoryinvoice"),
        ),
        migrations.AddConstraint(
            model_name="inventoryinvoice",
            constraint=models.UniqueConstraint(fields=("organization", "number"), name="billing_inventory_invoice_org_number_unique"),
        ),
    ]
