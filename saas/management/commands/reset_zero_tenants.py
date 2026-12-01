from __future__ import annotations

from getpass import getpass

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = (
        "DESTRUCTIVE: drop all project PostgreSQL schemas/tables and create a clean "
        "django-tenants public schema with localhost domains. Use only for zero-day reset."
    )

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="Confirm destructive reset without prompt.")
        parser.add_argument("--admin-username", default="", help="Optional initial superuser username.")
        parser.add_argument("--admin-email", default="", help="Optional initial superuser email.")
        parser.add_argument("--admin-password", default="", help="Optional initial superuser password. If omitted, prompt is used when username is set.")

    def _confirm(self, options):
        if options["yes"]:
            return
        self.stdout.write(self.style.WARNING("این دستور کل داده‌های پروژه، schemaها و جدول‌های PostgreSQL را حذف می‌کند."))
        answer = input("برای ادامه عبارت RESET را تایپ کنید: ")
        if answer != "RESET":
            raise CommandError("Reset cancelled.")

    def _drop_all_project_schemas(self):
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT schema_name
                FROM information_schema.schemata
                WHERE schema_name NOT IN ('information_schema', 'pg_catalog')
                  AND schema_name NOT LIKE 'pg_toast%'
                  AND schema_name NOT LIKE 'pg_temp_%'
                ORDER BY CASE WHEN schema_name = 'public' THEN 1 ELSE 0 END, schema_name
                """
            )
            schemas = [row[0] for row in cursor.fetchall()]
            for schema in schemas:
                cursor.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            cursor.execute('CREATE SCHEMA IF NOT EXISTS "public"')
            cursor.execute('GRANT ALL ON SCHEMA "public" TO public')
        return schemas

    def _create_default_tenant(self):
        from saas.models import Domain, Organization
        from saas.services import ensure_default_modules, ensure_default_plans

        tenant, _ = Organization.objects.get_or_create(
            schema_name="iranfixit_default",
            defaults={
                "name": "ایران فیکسیت",
                "slug": "iranfixit",
                "organization_type": Organization.TYPE_WORKSHOP,
                "status": "active",
                "is_default": True,
            },
        )
        changed = []
        if not tenant.is_default:
            tenant.is_default = True
            changed.append("is_default")
        if tenant.status != "active":
            tenant.status = "active"
            changed.append("status")
        if changed:
            tenant.save(update_fields=changed + ["updated_at"])
        Domain.objects.get_or_create(domain="localhost", defaults={"tenant": tenant, "is_primary": True})
        Domain.objects.get_or_create(domain="127.0.0.1", defaults={"tenant": tenant, "is_primary": False})
        ensure_default_modules()
        ensure_default_plans()
        return tenant

    def _create_admin(self, options):
        username = options["admin_username"].strip()
        if not username:
            return None
        User = get_user_model()
        email = options["admin_email"].strip()
        password = options["admin_password"] or getpass("Admin password: ")
        user, created = User.objects.get_or_create(username=username, defaults={"email": email, "is_staff": True, "is_superuser": True})
        if not created:
            user.email = email or user.email
            user.is_staff = True
            user.is_superuser = True
        user.set_password(password)
        user.save()
        return user

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError("reset_zero_tenants فقط برای PostgreSQL است.")
        self._confirm(options)
        dropped = self._drop_all_project_schemas()
        self.stdout.write(self.style.WARNING("Dropped schemas: " + (", ".join(dropped) if dropped else "none")))
        call_command("migrate_schemas", shared=True, interactive=False, verbosity=options.get("verbosity", 1))
        tenant = self._create_default_tenant()
        admin = self._create_admin(options)
        self.stdout.write(self.style.SUCCESS(f"Clean django-tenants default schema is ready: {tenant.schema_name}"))
        if admin:
            self.stdout.write(self.style.SUCCESS(f"Superuser ready: {admin.username}"))
