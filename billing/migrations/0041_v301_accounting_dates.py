from datetime import date

from django.db import migrations, models
from django.utils import timezone


_DIGIT_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _parse_document_date(raw):
    text = str(raw or "").translate(_DIGIT_TRANS).strip().replace("-", "/")
    parts = text.split("/")
    if len(parts) != 3:
        return None
    try:
        year, month, day = (int(part) for part in parts)
        if year < 1700:
            import jdatetime
            return jdatetime.date(year, month, day).togregorian()
        return date(year, month, day)
    except (ImportError, TypeError, ValueError, OverflowError):
        return None


def backfill_inventory_invoice_transaction_date(apps, schema_editor):
    """Backfill inventory document dates without changing ledger history.

    Existing FinancialTransaction rows are deliberately not rewritten here:
    doing so would also require rebuilding daily/monthly derived summaries and
    could move historical entries across closed fiscal periods. The integrity
    audit reports those historical mismatches for an explicit operator-led fix.
    """
    InventoryInvoice = apps.get_model("billing", "InventoryInvoice")
    for row in InventoryInvoice.objects.all().only("id", "document_date", "created_at").iterator(chunk_size=1000):
        parsed = _parse_document_date(row.document_date)
        if parsed is None:
            parsed = row.created_at.date() if row.created_at else timezone.localdate()
        InventoryInvoice.objects.filter(pk=row.pk).update(transaction_date=parsed)


class Migration(migrations.Migration):
    dependencies = [("billing", "0040_v3_accounting_integrity")]

    operations = [
        migrations.AddField(
            model_name="inventoryinvoice",
            name="transaction_date",
            field=models.DateField(db_index=True, default=timezone.localdate),
        ),
        migrations.RunPython(backfill_inventory_invoice_transaction_date, migrations.RunPython.noop),
        migrations.AddIndex(
            model_name="inventoryinvoice",
            index=models.Index(
                fields=["organization", "document_type", "transaction_date", "id"],
                name="invdoc_org_txdate_idx",
            ),
        ),
    ]
