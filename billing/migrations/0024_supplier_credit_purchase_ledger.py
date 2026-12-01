import django.db.models.deletion
from django.db import migrations, models


def ensure_supplier_credit_schema(apps, schema_editor):
    """Create the source FK column idempotently before the data backfill.

    The previous release mixed the backfill and partial unique index in one
    atomic migration. PostgreSQL can reject the index while deferred trigger
    events are pending. This operation is deliberately idempotent so a tenant
    can safely resume after an interrupted migration.
    """
    vendor = schema_editor.connection.vendor
    qn = schema_editor.quote_name
    table = qn("billing_financialtransaction")
    column = qn("repair_issue_cost_id")

    with schema_editor.connection.cursor() as cursor:
        columns = {
            info.name
            for info in schema_editor.connection.introspection.get_table_description(
                cursor, "billing_financialtransaction"
            )
        }

    if "repair_issue_cost_id" not in columns:
        if vendor == "postgresql":
            schema_editor.execute(
                f"ALTER TABLE {table} ADD COLUMN {column} bigint NULL"
            )
        else:
            schema_editor.execute(
                f"ALTER TABLE {table} ADD COLUMN {column} bigint NULL"
            )

    # Keep the ordinary FK lookup index even though the later partial unique
    # index also covers this column together with organization_id.
    schema_editor.execute(
        "CREATE INDEX IF NOT EXISTS "
        "billing_financialtransaction_repair_issue_cost_id_idx "
        f"ON {table} ({column})"
    )

    if vendor == "postgresql":
        schema_editor.execute(
            f"""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1
                    FROM pg_constraint
                    WHERE conrelid = 'billing_financialtransaction'::regclass
                      AND contype = 'f'
                      AND strpos(
                          pg_get_constraintdef(oid),
                          'FOREIGN KEY (repair_issue_cost_id)'
                      ) = 1
                ) THEN
                    ALTER TABLE {table}
                    ADD CONSTRAINT billing_financialtransaction_repair_issue_cost_fk
                    FOREIGN KEY ({column})
                    REFERENCES {qn('repairs_repairissuecost')} ({qn('id')})
                    DEFERRABLE INITIALLY DEFERRED;
                END IF;
            END $$;
            """
        )


def backfill_supplier_credit_purchases(apps, schema_editor):
    RepairIssueCost = apps.get_model("repairs", "RepairIssueCost")
    AccountParty = apps.get_model("billing", "AccountParty")
    FinancialTransaction = apps.get_model("billing", "FinancialTransaction")
    Invoice = apps.get_model("billing", "Invoice")

    for issue in RepairIssueCost.objects.filter(
        payment_method="credit",
        part_buy_price__gt=0,
    ).exclude(seller="").iterator(chunk_size=500):
        if not issue.organization_id:
            continue
        seller_name = (issue.seller or "").strip()
        if not seller_name:
            continue
        party = AccountParty.objects.filter(
            organization_id=issue.organization_id,
            kind="supplier",
            name__iexact=seller_name,
        ).order_by("id").first()
        if party is None:
            party = AccountParty.objects.create(
                organization_id=issue.organization_id,
                name=seller_name,
                kind="supplier",
                phone="",
                note="فروشنده قطعه؛ ایجاد خودکار از خرید نسیه تعمیر.",
            )
        invoice = Invoice.objects.filter(repair_id=issue.repair_id).order_by("id").first()
        FinancialTransaction.objects.update_or_create(
            organization_id=issue.organization_id,
            repair_issue_cost_id=issue.id,
            kind="purchase",
            defaults={
                "amount": issue.part_buy_price,
                "method": "credit",
                "party_id": party.id,
                "invoice_id": getattr(invoice, "id", None),
                "description": (
                    f"خرید نسیه قطعه {issue.part_name or issue.title} از {seller_name} "
                    f"برای پرونده تعمیر {issue.repair_id}"
                )[:240],
            },
        )


class Migration(migrations.Migration):
    # PostgreSQL must commit the data backfill before the partial unique index
    # is created by migration 0025. Otherwise deferred FK trigger events can
    # cause ObjectInUse: pending trigger events.
    atomic = False

    dependencies = [
        ("repairs", "0081_auction_center_views_inquiries"),
        ("billing", "0023_accountparty_timestamps"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    ensure_supplier_credit_schema,
                    migrations.RunPython.noop,
                ),
            ],
            state_operations=[
                migrations.AlterField(
                    model_name="financialtransaction",
                    name="method",
                    field=models.CharField(
                        choices=[
                            ("cash", "نقدی"),
                            ("card", "کارت"),
                            ("transfer", "حواله/کارت به کارت"),
                            ("check", "چک"),
                            ("gateway", "درگاه"),
                            ("credit", "نسیه"),
                        ],
                        default="cash",
                        max_length=20,
                    ),
                ),
                migrations.AddField(
                    model_name="financialtransaction",
                    name="repair_issue_cost",
                    field=models.ForeignKey(
                        blank=True,
                        help_text="منبع خرید نسیه ثبت‌شده از جزئیات تعمیر",
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="financial_transactions",
                        to="repairs.repairissuecost",
                    ),
                ),
            ],
        ),
        migrations.RunPython(
            backfill_supplier_credit_purchases,
            migrations.RunPython.noop,
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.AddConstraint(
                    model_name="financialtransaction",
                    constraint=models.UniqueConstraint(
                        condition=models.Q(
                            kind="purchase",
                            repair_issue_cost__isnull=False,
                        ),
                        fields=("organization", "repair_issue_cost"),
                        name="billing_unique_credit_purchase_per_issue",
                    ),
                ),
            ],
        ),
    ]
