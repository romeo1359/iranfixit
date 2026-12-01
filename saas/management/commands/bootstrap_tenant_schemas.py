from __future__ import annotations

import re

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection

from saas.models import Domain, Organization
from saas.services import ensure_default_modules, ensure_default_plans


SCHEMA_RE = re.compile(r"[^a-z0-9_]+")
DEFAULT_TENANT_SCHEMA = "iranfixit_default"


def normalize_schema_name(value: str, fallback: str) -> str:
    raw = (value or fallback or "tenant").strip().lower().replace("-", "_")
    raw = SCHEMA_RE.sub("_", raw)
    raw = re.sub(r"_+", "_", raw).strip("_")
    if not raw:
        raw = fallback or "tenant"
    if not re.match(r"^[a-z_]", raw):
        raw = f"t_{raw}"
    return raw[:63]


def console_safe_text(value: object, stream) -> str:
    """Keep management commands usable when a Windows console is not UTF-8."""
    text = str(value)
    output_stream = getattr(stream, "_out", stream)
    encoding = getattr(output_stream, "encoding", None) or "utf-8"
    return text.encode(encoding, errors="backslashreplace").decode(encoding)


class Command(BaseCommand):
    help = "Create/repair django-tenants schema_name and Domain records for existing SaaS organizations."

    def add_arguments(self, parser):
        parser.add_argument("--create-schemas", action="store_true", help="CREATE SCHEMA IF NOT EXISTS for each organization on PostgreSQL.")
        parser.add_argument("--sync-domains", action="store_true", default=True, help="Create default localhost/custom-domain records.")
        parser.add_argument("--dry-run", action="store_true", help="Only print planned actions.")

    def handle(self, *args, **options):
        dry = options["dry_run"]
        create_schemas = options["create_schemas"]
        changes = 0

        if not dry and not Organization.objects.filter(is_default=True).exists():
            Organization.objects.create(
                name="ایران فیکسیت",
                slug="iranfixit",
                schema_name=DEFAULT_TENANT_SCHEMA,
                organization_type=Organization.TYPE_WORKSHOP,
                status="active",
                is_default=True,
            )
            ensure_default_modules()
            ensure_default_plans()
            changes += 1

        used = set(Organization.objects.exclude(schema_name="").values_list("schema_name", flat=True))

        for org in Organization.objects.order_by("-is_default", "id"):
            schema = org.schema_name
            if not schema or schema == "public":
                old_schema = schema
                if org.is_default and DEFAULT_TENANT_SCHEMA not in used:
                    schema = DEFAULT_TENANT_SCHEMA
                else:
                    base = normalize_schema_name(org.slug or org.name, f"tenant_{org.pk}")
                    if base == "public":
                        base = f"tenant_{org.pk}"
                    schema = base
                    suffix = 2
                    while schema in used:
                        suffix_text = f"_{suffix}"
                        schema = f"{base[:63-len(suffix_text)]}{suffix_text}"
                        suffix += 1
                self.stdout.write(console_safe_text(f"set schema_name: {org.name} -> {schema}", self.stdout))
                if not dry:
                    Organization.objects.filter(pk=org.pk).update(schema_name=schema)
                    org.schema_name = schema
                used.discard(old_schema)
                changes += 1
            used.add(schema)

            domains = []
            if org.custom_domain:
                domains.append(org.custom_domain.strip().lower())
            if org.is_default:
                domains.extend(["localhost", "127.0.0.1"])
                for host in getattr(settings, "ALLOWED_HOSTS", []):
                    if host and host not in {"*", "localhost", "127.0.0.1"} and not host.startswith("."):
                        domains.append(host.lower())
            elif org.slug:
                domains.append(f"{org.slug}.localhost")

            for i, domain in enumerate(dict.fromkeys(d for d in domains if d)):
                if not Domain.objects.filter(domain__iexact=domain).exists():
                    self.stdout.write(console_safe_text(f"create domain: {domain} -> {schema}", self.stdout))
                    if not dry:
                        Domain.objects.create(domain=domain, tenant=org, is_primary=i == 0)
                    changes += 1

            if create_schemas and schema and connection.vendor == "postgresql":
                self.stdout.write(f"ensure and migrate PostgreSQL schema: {schema}")
                if not dry:
                    from django_tenants.utils import schema_exists

                    if schema_exists(schema):
                        call_command(
                            "migrate_schemas",
                            tenant=True,
                            schema_name=schema,
                            interactive=False,
                            verbosity=options.get("verbosity", 1),
                        )
                    else:
                        org.create_schema(
                            check_if_exists=True,
                            sync_schema=True,
                            verbosity=options.get("verbosity", 1),
                        )
                changes += 1

        if not dry:
            ensure_default_modules()
            ensure_default_plans()

        if create_schemas and connection.vendor != "postgresql":
            self.stdout.write(self.style.WARNING("Schema creation skipped: current database is not PostgreSQL."))

        self.stdout.write(self.style.SUCCESS(f"Tenant bootstrap finished. Changes/planned actions: {changes}"))
