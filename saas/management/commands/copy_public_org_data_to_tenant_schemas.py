from __future__ import annotations

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from saas.models import Organization, TenantOwnedModel


class Command(BaseCommand):
    help = (
        "Copy legacy public-schema organization-owned rows into django-tenants schemas. "
        "Use after migrate_schemas has created tenant tables. PostgreSQL only."
    )

    def add_arguments(self, parser):
        parser.add_argument("--organization-id", type=int, help="Copy a single organization only.")
        parser.add_argument("--replace", action="store_true", help="Delete existing tenant rows for the same organization before copying.")
        parser.add_argument("--dry-run", action="store_true", help="Show what would be copied without writing rows.")

    def _tenant_models(self):
        models = []
        for model in apps.get_models():
            try:
                if issubclass(model, TenantOwnedModel) and not model._meta.abstract:
                    models.append(model)
            except TypeError:
                continue
        model_set = set(models)
        deps = {model: set() for model in models}
        for model in models:
            for field in model._meta.get_fields():
                if getattr(field, "many_to_one", False) and getattr(field, "remote_field", None):
                    related = field.remote_field.model
                    if related in model_set and related is not model:
                        deps[model].add(related)
        ordered = []
        while deps:
            ready = sorted([m for m, d in deps.items() if not d], key=lambda m: m._meta.db_table)
            if not ready:
                # A defensive fallback for unexpected cycles.
                ready = [sorted(deps, key=lambda m: m._meta.db_table)[0]]
            for model in ready:
                ordered.append(model)
                deps.pop(model, None)
                for remaining in deps.values():
                    remaining.discard(model)
        return ordered

    def _schema_exists(self, schema_name: str) -> bool:
        with connection.cursor() as cursor:
            cursor.execute("SELECT EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = %s)", [schema_name])
            return bool(cursor.fetchone()[0])

    def _table_columns(self, schema: str, table: str):
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = %s AND table_name = %s
                ORDER BY ordinal_position
                """,
                [schema, table],
            )
            return [row[0] for row in cursor.fetchall()]

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError("This command requires PostgreSQL.")
        if not getattr(settings, "USE_DJANGO_TENANTS", getattr(settings, "ENABLE_DJANGO_TENANTS", False)):
            raise CommandError("Set ENABLE_DJANGO_TENANTS=true before copying data into tenant schemas.")

        orgs = Organization.objects.exclude(schema_name="")
        if options.get("organization_id"):
            orgs = orgs.filter(pk=options["organization_id"])
        models = self._tenant_models()
        dry_run = options["dry_run"]
        replace = options["replace"]
        total = 0

        for org in orgs.order_by("id"):
            schema_name = org.schema_name
            if not self._schema_exists(schema_name):
                self.stderr.write(self.style.WARNING(f"Schema {schema_name} does not exist; skipping {org}."))
                continue
            self.stdout.write(f"Organization {org.pk} / {org.name} -> schema {schema_name}")
            with transaction.atomic():
                for model in models:
                    table = model._meta.db_table
                    public_columns = self._table_columns("public", table)
                    tenant_columns = self._table_columns(schema_name, table)
                    columns = [c for c in public_columns if c in tenant_columns]
                    if not columns or "organization_id" not in columns:
                        continue
                    quoted_cols = ", ".join(connection.ops.quote_name(c) for c in columns)
                    source = f'public.{connection.ops.quote_name(table)}'
                    target = f'{connection.ops.quote_name(schema_name)}.{connection.ops.quote_name(table)}'
                    with connection.cursor() as cursor:
                        cursor.execute(f"SELECT COUNT(*) FROM {source} WHERE organization_id = %s", [org.pk])
                        count = cursor.fetchone()[0]
                        if not count:
                            continue
                        self.stdout.write(f"  {table}: {count} row(s)")
                        total += count
                        if dry_run:
                            continue
                        if replace:
                            cursor.execute(f"DELETE FROM {target} WHERE organization_id = %s", [org.pk])
                        cursor.execute(
                            f"INSERT INTO {target} ({quoted_cols}) SELECT {quoted_cols} FROM {source} WHERE organization_id = %s ON CONFLICT DO NOTHING",
                            [org.pk],
                        )
                if dry_run:
                    transaction.set_rollback(True)
        self.stdout.write(self.style.SUCCESS(f"Copy finished. Candidate row count: {total}."))
