from __future__ import annotations

import os

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from saas.models import Organization


class Command(BaseCommand):
    help = "Run django-tenants migrate_schemas safely for IranFixit."

    def add_arguments(self, parser):
        parser.add_argument("--shared", action="store_true", help="Migrate only the public/shared schema.")
        parser.add_argument("--schema", default="", help="Specific tenant schema_name to migrate.")
        parser.add_argument(
            "--existing-only",
            action="store_true",
            help="Migrate organization schemas that already exist; never create legacy missing schemas.",
        )
        parser.add_argument(
            "--executor",
            choices=("standard", "multiprocessing"),
            default="standard",
            help="django-tenants executor used for the selected existing schemas.",
        )
        parser.add_argument("--noinput", action="store_true", help="Compatibility alias for non-interactive deployment scripts.")

    def handle(self, *args, **options):
        try:
            import django_tenants  # noqa: F401
        except Exception as exc:
            raise CommandError("django-tenants is not installed. Run: pip install -r requirements.txt") from exc

        if options["shared"]:
            call_command("migrate_schemas", shared=True, interactive=False)
            return

        if options["schema"]:
            schema_name = options["schema"]
            if options["existing_only"] and schema_name not in self._existing_schemas():
                raise CommandError(f'Tenant schema "{schema_name}" does not exist; refusing to create it.')
            call_command(
                "migrate_schemas",
                schema_name=schema_name,
                interactive=False,
                executor=options["executor"],
            )
            return

        if not options["existing_only"]:
            call_command("migrate_schemas", interactive=False, executor=options["executor"])
            return

        existing = self._existing_schemas()
        public_schema = "public"
        schemas = list(
            Organization.objects.exclude(schema_name="")
            .exclude(schema_name=public_schema)
            .filter(schema_name__in=existing)
            .order_by("schema_name")
            .values_list("schema_name", flat=True)
        )
        declared_count = Organization.objects.exclude(schema_name="").exclude(schema_name=public_schema).count()
        skipped_count = max(0, declared_count - len(schemas))
        if not schemas:
            self.stdout.write(self.style.WARNING("No existing organization schema requires migration."))
            return

        executor_name = options["executor"]
        if executor_name == "multiprocessing" and os.name == "nt":
            self.stdout.write(self.style.WARNING(
                "Multiprocessing tenant migrations require fork; using the standard executor on Windows."
            ))
            executor_name = "standard"

        from django_tenants.migration_executors import get_executor

        migration_options = {
            "app_label": None,
            "migration_name": None,
            "verbosity": options.get("verbosity", 1),
            "interactive": False,
            "database": "default",
            "fake": False,
            "fake_initial": False,
            "plan": False,
            "prune": False,
            "run_syncdb": False,
            "check_unapplied": False,
            "force_color": options.get("force_color", False),
            "no_color": options.get("no_color", False),
            "skip_checks": True,
        }
        self.stdout.write(
            f"Migrating {len(schemas)} existing tenant schema(s) with {executor_name}; "
            f"skipping {skipped_count} declared legacy schema(s) that do not exist."
        )
        get_executor(executor_name)((), migration_options).run_migrations(tenants=schemas)

    @staticmethod
    def _existing_schemas() -> set[str]:
        if connection.vendor != "postgresql":
            return set()
        with connection.cursor() as cursor:
            cursor.execute("SELECT nspname FROM pg_namespace")
            return {row[0] for row in cursor.fetchall()}
