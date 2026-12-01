from __future__ import annotations

from contextlib import contextmanager

from django.core.management.base import CommandError

from saas.models import Organization
from saas.context import reset_current_organization_id, set_current_organization_id
from saas.services import operational_schema_for_organization, public_schema_context, tenant_schema_context


def add_tenant_arguments(parser):
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--tenant", help="Tenant ID, UUID, slug or schema name")
    group.add_argument("--all-tenants", action="store_true", help="Explicitly process every tenant")


def selected_organizations(*, tenant=None, all_tenants=False):
    with public_schema_context():
        organizations = list(Organization.objects.order_by("id"))
    if all_tenants:
        return organizations
    selector = (tenant or "").strip()
    matches = [
        organization
        for organization in organizations
        if selector
        in {
            str(organization.pk),
            str(organization.public_id),
            organization.slug,
            organization.schema_name,
        }
    ]
    if not matches:
        raise CommandError(f"Tenant not found: {selector}")
    return matches


@contextmanager
def organization_schema(organization):
    schema_name = operational_schema_for_organization(organization) or organization.schema_name or "public"
    context_token = set_current_organization_id(organization.pk)
    try:
        with tenant_schema_context(schema_name):
            yield schema_name
    finally:
        reset_current_organization_id(context_token)

