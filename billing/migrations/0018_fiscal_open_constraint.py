from django.db import migrations, models
from django.utils import timezone


def normalize_duplicate_open_years(apps, schema_editor):
    """Keep the latest open fiscal year per organization before adding the constraint.

    Older releases already blocked duplicate open years in the UI, but this
    migration is intentionally defensive for records created from admin,
    imports, races, or partially upgraded tenant schemas.
    """
    FiscalYear = apps.get_model("billing", "FiscalYear")
    organization_ids = FiscalYear._base_manager.filter(status="open").values_list(
        "organization_id", flat=True
    ).distinct()
    for organization_id in organization_ids:
        rows = list(
            FiscalYear._base_manager.filter(
                organization_id=organization_id,
                status="open",
            ).order_by("-start_date", "-id")
        )
        for row in rows[1:]:
            note = (row.closing_note or "").strip()
            marker = "بسته‌شدن خودکار رکورد تکراری هنگام ارتقا به 20.10.0"
            row.status = "closed"
            row.closed_at = row.closed_at or timezone.now()
            row.closing_note = f"{note}\n{marker}".strip()
            row.save(update_fields=["status", "closed_at", "closing_note", "updated_at"])


class Migration(migrations.Migration):
    dependencies = [("billing", "0017_card_reader_and_transaction_destination")]
    operations = [
        migrations.RunPython(normalize_duplicate_open_years, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="fiscalyear",
            constraint=models.UniqueConstraint(
                fields=("organization",),
                condition=models.Q(status="open"),
                name="billing_one_open_fiscal_year_per_org",
            ),
        ),
    ]
