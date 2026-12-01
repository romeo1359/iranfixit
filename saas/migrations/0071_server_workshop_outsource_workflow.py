"""Add robust target result and cross-workshop settlement state.

The production tenant fleet contains legacy schemas with partially-applied DDL
from old hotfixes. Conditional DDL allows safe continuation without dropping or
rewriting existing accounting data.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def ensure_workshop_outsource_schema(apps, schema_editor):
    connection = schema_editor.connection
    qn = schema_editor.quote_name
    model = apps.get_model("saas", "WorkshopOutsourceJob")
    table = qn(model._meta.db_table)
    columns = [
        ("target_schema_name", "varchar(63) NOT NULL DEFAULT ''"),
        ("source_financial_transaction_id", "bigint NULL"),
        ("target_financial_transaction_id", "bigint NULL"),
        ("accounting_posted_at", "timestamp with time zone NULL"),
        ("target_result", "varchar(20) NOT NULL DEFAULT ''"),
        ("settlement_status", "varchar(20) NOT NULL DEFAULT 'unpaid'"),
        ("settlement_method", "varchar(20) NOT NULL DEFAULT ''"),
        ("source_settlement_account_type", "varchar(20) NOT NULL DEFAULT ''"),
        ("source_settlement_account_id", "bigint NULL"),
        ("target_settlement_account_type", "varchar(20) NOT NULL DEFAULT ''"),
        ("target_settlement_account_id", "bigint NULL"),
        ("source_settlement_transaction_id", "bigint NULL"),
        ("target_settlement_transaction_id", "bigint NULL"),
        ("settlement_requested_by_id", "bigint NULL"),
        ("settlement_confirmed_by_id", "bigint NULL"),
        ("settlement_requested_at", "timestamp with time zone NULL"),
        ("settlement_completed_at", "timestamp with time zone NULL"),
    ]
    with connection.cursor() as cursor:
        if connection.vendor == "sqlite":
            cursor.execute(f"PRAGMA table_info({table})")
            existing_columns = {row[1] for row in cursor.fetchall()}
            for name, definition in columns:
                if name in existing_columns:
                    continue
                sqlite_definition = (
                    definition.replace("timestamp with time zone", "TEXT")
                    .replace("varchar(63)", "TEXT")
                    .replace("varchar(20)", "TEXT")
                    .replace("bigint", "INTEGER")
                )
                cursor.execute(
                    f"ALTER TABLE {table} ADD COLUMN {qn(name)} {sqlite_definition}"
                )
            cursor.execute(
                f"CREATE INDEX IF NOT EXISTS {qn('saas_outsource_settle_status_idx')} "
                f"ON {table} ({qn('settlement_status')})"
            )
            return
        for name, definition in columns:
            cursor.execute(
                f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {qn(name)} {definition}"
            )
        for constraint_name, column_name in (
            ("saas_outsource_settle_requested_user_fk", "settlement_requested_by_id"),
            ("saas_outsource_settle_confirmed_user_fk", "settlement_confirmed_by_id"),
        ):
            cursor.execute(
                "SELECT 1 FROM pg_constraint WHERE conname = %s AND conrelid = to_regclass(%s)",
                [constraint_name, model._meta.db_table],
            )
            if not cursor.fetchone():
                cursor.execute(
                    f"ALTER TABLE {table} ADD CONSTRAINT {qn(constraint_name)} "
                    f"FOREIGN KEY ({qn(column_name)}) REFERENCES {qn('auth_user')} ({qn('id')}) "
                    "DEFERRABLE INITIALLY DEFERRED"
                )
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS {qn('saas_outsource_settle_status_idx')} "
            f"ON {table} ({qn('settlement_status')})"
        )


def backfill_legacy_successful_outsource_results(apps, schema_editor):
    WorkshopOutsourceJob = apps.get_model("saas", "WorkshopOutsourceJob")
    WorkshopOutsourceJob.objects.filter(
        status__in=["ready", "finalized"], target_cost_toman__gt=0, target_result=""
    ).update(target_result="success")


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0070_saas_card_transfer"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunPython(ensure_workshop_outsource_schema, noop_reverse)],
            state_operations=[
                migrations.AddField("workshopoutsourcejob", "target_schema_name", models.CharField(blank=True, default="", max_length=63)),
                migrations.AddField("workshopoutsourcejob", "source_financial_transaction_id", models.PositiveBigIntegerField(blank=True, null=True)),
                migrations.AddField("workshopoutsourcejob", "target_financial_transaction_id", models.PositiveBigIntegerField(blank=True, null=True)),
                migrations.AddField("workshopoutsourcejob", "accounting_posted_at", models.DateTimeField(blank=True, null=True)),
                migrations.AddField(
                    "workshopoutsourcejob", "target_result",
                    models.CharField(blank=True, choices=[("", "ثبت نشده"), ("success", "تعمیر موفق"), ("failed", "تعمیر ناموفق"), ("no_action", "بدون اقدام")], default="", max_length=20),
                ),
                migrations.AddField(
                    "workshopoutsourcejob", "settlement_status",
                    models.CharField(choices=[("unpaid", "بدهی باز"), ("requested", "در انتظار تأیید دریافت مقصد"), ("settled", "تسویه شده")], db_index=True, default="unpaid", max_length=20),
                ),
                migrations.AddField("workshopoutsourcejob", "settlement_method", models.CharField(blank=True, default="", max_length=20)),
                migrations.AddField("workshopoutsourcejob", "source_settlement_account_type", models.CharField(blank=True, default="", max_length=20)),
                migrations.AddField("workshopoutsourcejob", "source_settlement_account_id", models.PositiveBigIntegerField(blank=True, null=True)),
                migrations.AddField("workshopoutsourcejob", "target_settlement_account_type", models.CharField(blank=True, default="", max_length=20)),
                migrations.AddField("workshopoutsourcejob", "target_settlement_account_id", models.PositiveBigIntegerField(blank=True, null=True)),
                migrations.AddField("workshopoutsourcejob", "source_settlement_transaction_id", models.PositiveBigIntegerField(blank=True, null=True)),
                migrations.AddField("workshopoutsourcejob", "target_settlement_transaction_id", models.PositiveBigIntegerField(blank=True, null=True)),
                migrations.AddField(
                    "workshopoutsourcejob", "settlement_requested_by",
                    models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="workshop_outsource_settlements_requested", to=settings.AUTH_USER_MODEL),
                ),
                migrations.AddField(
                    "workshopoutsourcejob", "settlement_confirmed_by",
                    models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="workshop_outsource_settlements_confirmed", to=settings.AUTH_USER_MODEL),
                ),
                migrations.AddField("workshopoutsourcejob", "settlement_requested_at", models.DateTimeField(blank=True, null=True)),
                migrations.AddField("workshopoutsourcejob", "settlement_completed_at", models.DateTimeField(blank=True, null=True)),
            ],
        ),
        migrations.RunPython(backfill_legacy_successful_outsource_results, migrations.RunPython.noop),
    ]
