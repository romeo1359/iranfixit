"""Idempotent shared-counterparty fields for cross-workshop accounting."""

from django.db import migrations, models


def ensure_outsource_schema(apps, schema_editor):
    """Repair older tenant schemas that have DDL but lack the migration row."""
    connection = schema_editor.connection
    qn = schema_editor.quote_name
    tables = {
        model_name: apps.get_model("billing", model_name)._meta.db_table
        for model_name in ("AccountParty", "FinancialDailySummary", "FinancialMonthlySummary")
    }
    if connection.vendor == "sqlite":
        # The production repair is intentionally idempotent PostgreSQL DDL.
        # SQLite is used by the isolated release test suite; its ALTER TABLE
        # syntax has no ADD COLUMN IF NOT EXISTS, so add only missing fields.
        with connection.cursor() as cursor:
            for model_name, field_names in {
                "AccountParty": ("external_organization_id",),
                "FinancialDailySummary": ("outsource_payable_total", "outsource_income_total"),
                "FinancialMonthlySummary": ("outsource_payable_total", "outsource_income_total"),
            }.items():
                table_name = tables[model_name]
                cursor.execute(f"PRAGMA table_info({qn(table_name)})")
                existing_columns = {row[1] for row in cursor.fetchall()}
                for field_name in field_names:
                    if field_name in existing_columns:
                        continue
                    column_type = (
                        "bigint NULL"
                        if field_name == "external_organization_id"
                        else "numeric(20, 2) NOT NULL DEFAULT 0"
                    )
                    cursor.execute(
                        f"ALTER TABLE {qn(table_name)} ADD COLUMN {qn(field_name)} {column_type}"
                    )
            cursor.execute(
                f"CREATE UNIQUE INDEX IF NOT EXISTS {qn('billing_org_external_party_unique')} "
                f"ON {qn(tables['AccountParty'])} "
                f"({qn('organization_id')}, {qn('external_organization_id')}) "
                f"WHERE {qn('external_organization_id')} IS NOT NULL"
            )
        return
    if connection.vendor != "postgresql":
        raise RuntimeError(f"Unsupported database vendor for outsource integrity migration: {connection.vendor}")
    with connection.cursor() as cursor:
        cursor.execute(
            f"ALTER TABLE {qn(tables['AccountParty'])} "
            f"ADD COLUMN IF NOT EXISTS {qn('external_organization_id')} bigint NULL"
        )
        # A composite unique index supports scoped lookups and closes duplicate
        # counterparty races while tolerating null values on legacy people.
        cursor.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {qn('billing_org_external_party_unique')} "
            f"ON {qn(tables['AccountParty'])} ({qn('organization_id')}, {qn('external_organization_id')}) "
            f"WHERE {qn('external_organization_id')} IS NOT NULL"
        )
        for model_name in ("FinancialDailySummary", "FinancialMonthlySummary"):
            table = qn(tables[model_name])
            for field_name in ("outsource_payable_total", "outsource_income_total"):
                cursor.execute(
                    f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {qn(field_name)} "
                    "numeric(20, 2) NOT NULL DEFAULT 0"
                )


def noop_reverse(apps, schema_editor):
    # The conditional DDL is intentionally additive and safe to retry.
    pass


class Migration(migrations.Migration):
    dependencies = [("billing", "0042_cashbox_and_intake_deposit_ledger")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunPython(ensure_outsource_schema, noop_reverse)],
            state_operations=[
                migrations.AddField(
                    model_name="accountparty",
                    name="external_organization_id",
                    field=models.PositiveBigIntegerField(
                        blank=True,
                        db_index=True,
                        help_text="شناسه سازمان همکار در public schema؛ برای حساب‌های بین‌تعمیرگاهی.",
                        null=True,
                    ),
                ),
                migrations.AddConstraint(
                    model_name="accountparty",
                    constraint=models.UniqueConstraint(
                        fields=("organization", "external_organization_id"),
                        condition=models.Q(external_organization_id__isnull=False),
                        name="billing_org_external_party_unique",
                    ),
                ),
                migrations.AlterField(
                    model_name="financialtransaction",
                    name="kind",
                    field=models.CharField(
                        choices=[
                            ("receipt", "دریافت"),
                            ("payment", "پرداخت"),
                            ("expense", "هزینه"),
                            ("petty_in", "شارژ تنخواه"),
                            ("petty_out", "خرج از تنخواه"),
                            ("party_debt", "بدهکار شدن طرف حساب"),
                            ("party_credit", "بستانکار شدن / بازگشت بدهی طرف حساب"),
                            ("outsource_payable", "بدهی واسپاری تعمیر"),
                            ("outsource_income", "درآمد واسپاری تعمیر"),
                            ("purchase", "خرید قطعه"),
                            ("sale", "فروش قطعه"),
                            ("sale_return", "مرجوعی فروش / زیان"),
                            ("cash_withdrawal", "انتقال بانک به صندوق"),
                            ("cash_deposit", "انتقال صندوق به بانک"),
                        ],
                        max_length=20,
                    ),
                ),
                migrations.AddField(
                    model_name="financialdailysummary",
                    name="outsource_payable_total",
                    field=models.DecimalField(decimal_places=2, default=0, max_digits=20),
                ),
                migrations.AddField(
                    model_name="financialdailysummary",
                    name="outsource_income_total",
                    field=models.DecimalField(decimal_places=2, default=0, max_digits=20),
                ),
                migrations.AddField(
                    model_name="financialmonthlysummary",
                    name="outsource_payable_total",
                    field=models.DecimalField(decimal_places=2, default=0, max_digits=20),
                ),
                migrations.AddField(
                    model_name="financialmonthlysummary",
                    name="outsource_income_total",
                    field=models.DecimalField(decimal_places=2, default=0, max_digits=20),
                ),
            ],
        ),
    ]
