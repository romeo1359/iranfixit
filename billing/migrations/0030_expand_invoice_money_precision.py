from django.db import migrations, models


def normalize_legacy_invoice_values(apps, schema_editor):
    Invoice = apps.get_model("billing", "Invoice")
    # A discount larger than the invoice total is invalid accounting data and
    # occurred in a small number of legacy SQLite rows. Clamp only that invalid
    # portion; genuine customer overpayments remain intact as credit balances.
    for invoice in Invoice.objects.filter(discount_amount__gt=models.F("total_cost")).iterator(chunk_size=500):
        invoice.discount_amount = max(invoice.total_cost, 0)
        invoice.save(update_fields=["discount_amount"])


class Migration(migrations.Migration):
    dependencies = [("billing", "0029_inventory_returns_recurring_expenses")]

    operations = [
        migrations.AlterField(model_name="invoice", name="total_cost", field=models.DecimalField(decimal_places=2, default=0, max_digits=16)),
        migrations.AlterField(model_name="invoice", name="discount_amount", field=models.DecimalField(decimal_places=2, default=0, max_digits=16)),
        migrations.AlterField(model_name="invoice", name="deposit_amount", field=models.DecimalField(decimal_places=2, default=0, max_digits=16)),
        migrations.AlterField(model_name="invoice", name="paid_amount", field=models.DecimalField(decimal_places=2, default=0, max_digits=16)),
        migrations.AlterField(model_name="invoice", name="credit_amount", field=models.DecimalField(decimal_places=2, default=0, max_digits=16)),
        migrations.RunPython(normalize_legacy_invoice_values, migrations.RunPython.noop),
    ]
