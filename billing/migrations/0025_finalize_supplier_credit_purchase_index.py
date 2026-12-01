from django.db import migrations
from django.db.models import Count


def deduplicate_supplier_credit_purchases(apps, schema_editor):
    FinancialTransaction = apps.get_model("billing", "FinancialTransaction")
    duplicates = (
        FinancialTransaction.objects.filter(
            kind="purchase",
            repair_issue_cost_id__isnull=False,
        )
        .values("organization_id", "repair_issue_cost_id")
        .annotate(row_count=Count("id"))
        .filter(row_count__gt=1)
    )
    for item in duplicates.iterator(chunk_size=200):
        rows = FinancialTransaction.objects.filter(
            kind="purchase",
            organization_id=item["organization_id"],
            repair_issue_cost_id=item["repair_issue_cost_id"],
        ).order_by("-id")
        keep = rows.first()
        if keep is not None:
            rows.exclude(id=keep.id).delete()


def create_unique_purchase_index(apps, schema_editor):
    table = schema_editor.quote_name("billing_financialtransaction")
    schema_editor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS "
        "billing_unique_credit_purchase_per_issue "
        f"ON {table} (organization_id, repair_issue_cost_id) "
        "WHERE kind = 'purchase' AND repair_issue_cost_id IS NOT NULL"
    )


class Migration(migrations.Migration):
    # The deduplication must commit before PostgreSQL creates the unique index.
    atomic = False

    dependencies = [
        ("billing", "0024_supplier_credit_purchase_ledger"),
    ]

    operations = [
        migrations.RunPython(
            deduplicate_supplier_credit_purchases,
            migrations.RunPython.noop,
        ),
        migrations.RunPython(
            create_unique_purchase_index,
            migrations.RunPython.noop,
        ),
    ]
