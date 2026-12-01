from django.db import migrations, models
import django.db.models.deletion


def force_accounting_money_precision(apps, schema_editor):
    """Repair production schema drift even when migration 0039 is marked applied.

    The application state has expected numeric(18,2) since 0039, but historical
    production dumps can still contain numeric(14,2). Because billing is a
    tenant app this migration runs in each tenant schema under django-tenants.
    """
    if schema_editor.connection.vendor != "postgresql":
        return

    existing_tables = set(schema_editor.connection.introspection.table_names())
    quote = schema_editor.quote_name
    for table_name in ("billing_financialtransaction", "billing_check"):
        if table_name not in existing_tables:
            continue
        schema_editor.execute(
            f"ALTER TABLE {quote(table_name)} "
            f"ALTER COLUMN {quote('amount')} TYPE numeric(18,2)"
        )


def add_fail_closed_money_constraints(apps, schema_editor):
    """Protect new PostgreSQL writes without invalidating legacy dirty rows.

    ``NOT VALID`` skips the expensive/fragile historical table scan while still
    enforcing the check for every new or updated row. The integrity audit can
    be used to clean legacy violations before operators validate constraints.
    """
    if schema_editor.connection.vendor != "postgresql":
        return

    existing_tables = set(schema_editor.connection.introspection.table_names())
    quote = schema_editor.quote_name
    constraints = [
        ("billing_financialtransaction", "billing_v3_fintx_amount_positive", "amount > 0"),
        ("billing_check", "billing_v3_check_amount_positive", "amount > 0"),
        ("billing_paymenttransaction", "billing_v3_paytx_amount_positive", "amount_toman > 0"),
        ("billing_personalpaymenttransaction", "billing_v3_ppaytx_amount_positive", "amount_toman > 0"),
        ("billing_inventoryinvoiceline", "billing_v3_invline_qty_positive", "quantity > 0"),
        ("billing_inventoryinvoiceline", "billing_v3_invline_price_nonnegative", "unit_price >= 0"),
    ]
    schema_name = getattr(schema_editor.connection, "schema_name", None)
    for table_name, constraint_name, expression in constraints:
        if table_name not in existing_tables:
            continue
        with schema_editor.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT 1
                FROM pg_constraint c
                JOIN pg_class t ON t.oid = c.conrelid
                JOIN pg_namespace n ON n.oid = t.relnamespace
                WHERE n.nspname = %s AND t.relname = %s AND c.conname = %s
                """,
                [schema_name, table_name, constraint_name],
            )
            exists = cursor.fetchone() is not None
        if not exists:
            schema_editor.execute(
                f"ALTER TABLE {quote(table_name)} "
                f"ADD CONSTRAINT {quote(constraint_name)} CHECK ({expression}) NOT VALID"
            )


class Migration(migrations.Migration):
    dependencies = [("billing", "0039_check_accounting_lifecycle")]

    operations = [
        migrations.RunPython(force_accounting_money_precision, migrations.RunPython.noop),
        migrations.RunPython(add_fail_closed_money_constraints, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="financialtransaction",
            name="repair_issue_cost",
            field=models.ForeignKey(
                blank=True,
                help_text="منبع خرید نسیه ثبت‌شده از جزئیات تعمیر",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="financial_transactions",
                to="repairs.repairissuecost",
            ),
        ),
    ]
