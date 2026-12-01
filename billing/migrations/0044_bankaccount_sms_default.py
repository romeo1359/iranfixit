from django.db import migrations, models


def ensure_sms_default_schema(apps, schema_editor):
    """Repair safely if a previous multi-tenant run stopped mid-schema."""
    bank_account = apps.get_model("billing", "BankAccount")
    connection = schema_editor.connection
    schema_name = getattr(connection, "schema_name", None)
    table_name = bank_account._meta.db_table
    if connection.vendor == "sqlite" and not schema_name:
        # SQLite-backed test databases do not have tenant schemas.  The
        # previous implementation returned here, leaving Django's migration
        # state ahead of the physical schema (and every BankAccount insert
        # then failed because the model includes this field).
        with connection.cursor() as cursor:
            tables = set(connection.introspection.table_names(cursor))
            if table_name not in tables:
                return
            columns = {
                column.name
                for column in connection.introspection.get_table_description(cursor, table_name)
            }
            if "is_sms_default" not in columns:
                cursor.execute(
                    f"ALTER TABLE {schema_editor.quote_name(table_name)} "
                    f"ADD COLUMN {schema_editor.quote_name('is_sms_default')} "
                    "boolean NOT NULL DEFAULT 0"
                )
            quote = schema_editor.quote_name
            cursor.execute(
                f"CREATE UNIQUE INDEX IF NOT EXISTS {quote('billing_org_sms_default_bank_unique')} "
                f"ON {quote(table_name)} ({quote('organization_id')}) "
                f"WHERE {quote('is_sms_default')}"
            )
        return
    if not schema_name:
        return
    quoted_schema = schema_editor.quote_name(schema_name)
    quoted_table = schema_editor.quote_name(table_name)
    qualified_table = f"{quoted_schema}.{quoted_table}"
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass(%s)", [f"{schema_name}.{table_name}"])
        if not cursor.fetchone()[0]:
            return
        cursor.execute(
            f"ALTER TABLE {qualified_table} "
            "ADD COLUMN IF NOT EXISTS is_sms_default boolean NOT NULL DEFAULT false"
        )
        cursor.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS "
            f"{schema_editor.quote_name('billing_org_sms_default_bank_unique')} "
            f"ON {qualified_table} (organization_id) WHERE is_sms_default"
        )
        field_index = schema_editor._create_index_name(
            table_name,
            ["is_sms_default"],
            suffix="_idx",
        )
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS {schema_editor.quote_name(field_index)} "
            f"ON {qualified_table} (is_sms_default)"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0043_outsource_party_integrity"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunPython(ensure_sms_default_schema, migrations.RunPython.noop)],
            state_operations=[
                migrations.AddField(
                    model_name="bankaccount",
                    name="is_sms_default",
                    field=models.BooleanField(db_index=True, default=False),
                ),
                migrations.AddConstraint(
                    model_name="bankaccount",
                    constraint=models.UniqueConstraint(
                        condition=models.Q(is_sms_default=True),
                        fields=("organization",),
                        name="billing_org_sms_default_bank_unique",
                    ),
                ),
            ],
        ),
    ]
