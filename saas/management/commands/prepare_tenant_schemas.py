from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection, transaction

from saas.models import Domain, Organization
from saas.tenant_utils import default_domain_for_organization, make_schema_name


class Command(BaseCommand):
    help = "Prepare django-tenants schema names/domains and optionally create tenant schemas."

    def add_arguments(self, parser):
        parser.add_argument("--base-domain", default="localhost", help="Base domain used to create default tenant domains.")
        parser.add_argument("--create-schemas", action="store_true", help="Create missing PostgreSQL schemas when django-tenants is enabled.")
        parser.add_argument("--sync-schema", action="store_true", help="Run tenant app migrations while creating schemas.")

    def handle(self, *args, **options):
        base_domain = options["base_domain"]
        create_schemas = options["create_schemas"]
        sync_schema = options["sync_schema"]
        prepared = 0
        domains = 0
        schemas = 0

        with transaction.atomic():
            for org in Organization.objects.all().order_by("id"):
                changed = []
                if not getattr(org, "schema_name", None):
                    org.schema_name = make_schema_name(org)
                    changed.append("schema_name")
                if changed:
                    org.save(update_fields=changed + ["updated_at"])
                prepared += 1
                domain = (org.custom_domain or "").strip().lower() or default_domain_for_organization(org, base_domain)
                _, created = Domain.objects.get_or_create(
                    domain=domain,
                    defaults={"tenant": org, "is_primary": True},
                )
                if created:
                    domains += 1

        if create_schemas:
            if not getattr(settings, "USE_DJANGO_TENANTS", getattr(settings, "ENABLE_DJANGO_TENANTS", False)):
                self.stderr.write(self.style.WARNING("ENABLE_DJANGO_TENANTS is not active; schema creation skipped."))
            elif connection.vendor != "postgresql":
                self.stderr.write(self.style.WARNING("django-tenants schema creation requires PostgreSQL."))
            else:
                for org in Organization.objects.exclude(schema_name="").order_by("id"):
                    if hasattr(org, "create_schema"):
                        org.create_schema(check_if_exists=True, sync_schema=sync_schema)
                        schemas += 1

        self.stdout.write(self.style.SUCCESS(
            f"Prepared {prepared} organizations, created {domains} domains, touched {schemas} schemas."
        ))
