from __future__ import annotations

import time
from urllib.parse import urlparse

from asgiref.sync import sync_to_async
from django.conf import settings
from django.db import connection
from django.db.models import Q

from .models import Organization, OrganizationMembership


BUSINESS_ROLE_TYPES = {
    "workshop": Organization.TYPE_WORKSHOP,
    "staff": Organization.TYPE_WORKSHOP,
    "technician": Organization.TYPE_WORKSHOP,
    "supplier": Organization.TYPE_SUPPLIER,
    "courier": Organization.TYPE_COURIER,
    "warranty": Organization.TYPE_WARRANTY,
}


_DEFAULT_TENANT_CACHE = {"value": None, "expires_at": 0.0}


def _default_tenant():
    now = time.monotonic()
    if _DEFAULT_TENANT_CACHE["expires_at"] > now:
        return _DEFAULT_TENANT_CACHE["value"]
    tenant = (
        Organization.objects.filter(is_default=True, status__in=["trial", "active"])
        .order_by("id")
        .first()
        or Organization.objects.filter(status__in=["trial", "active"]).order_by("id").first()
    )
    # Role domains all use the same controlled bootstrap tenant.  Keeping that
    # stable model instance briefly in-process removes one public-schema query
    # from every request while still observing administrative changes quickly.
    _DEFAULT_TENANT_CACHE["value"] = tenant
    _DEFAULT_TENANT_CACHE["expires_at"] = now + 30.0
    return tenant


def _shared_public_hosts():
    hosts = set(getattr(settings, "PUBLIC_DOMAIN_ALIASES", ()))
    if getattr(settings, "PUBLIC_DOMAIN", ""):
        hosts.add(settings.PUBLIC_DOMAIN)
        hosts.add(f"www.{settings.PUBLIC_DOMAIN}")
    payment_host = urlparse(getattr(settings, "PAYMENT_PUBLIC_SITE_URL", "") or "").hostname
    if payment_host:
        hosts.add(payment_host.lower())
    return hosts


def _tenant_for_user_role(user_id, role_key):
    """Resolve the authenticated organization used for row-level scoping.

    Shared role hostnames intentionally stay on the controlled marketplace
    schema; this function selects the business boundary inside that schema.
    """
    if not user_id or role_key in {"admin", "user", "api"}:
        return None

    organization_type = BUSINESS_ROLE_TYPES.get(role_key)
    if not organization_type:
        return None

    if role_key in {"workshop", "supplier", "courier", "warranty"}:
        owned = (
            Organization.objects.filter(
                owner_id=user_id,
                organization_type=organization_type,
                status__in=["trial", "active"],
            )
            .order_by("-is_default", "id")
            .first()
        )
        if owned:
            return owned

    membership_qs = OrganizationMembership.objects.filter(
        user_id=user_id,
        status="active",
        organization__status__in=["trial", "active"],
        organization__organization_type=organization_type,
    )
    if role_key == "technician":
        membership_qs = membership_qs.filter(role="technician")
    elif role_key == "courier":
        membership_qs = membership_qs.filter(Q(role="courier") | Q(organization__organization_type=organization_type))
    elif role_key == "staff":
        membership_qs = membership_qs.exclude(role__in=["technician", "courier"])
    else:
        membership_qs = membership_qs.filter(role="owner").filter(
            Q(organization__owner_id=user_id) | Q(organization__owner__isnull=True)
        )

    membership = membership_qs.select_related("organization").order_by("-is_primary", "id").first()
    if membership:
        return membership.organization

    if role_key in {"staff", "technician"}:
        fallback_membership = (
            OrganizationMembership.objects.filter(
                user_id=user_id,
                status="active",
                organization__status__in=["trial", "active"],
                organization__organization_type=Organization.TYPE_WORKSHOP,
            )
            .select_related("organization")
            .order_by("-is_primary", "id")
            .first()
        )
        if fallback_membership:
            return fallback_membership.organization

    owned = (
        Organization.objects.filter(
            owner_id=user_id,
            organization_type=organization_type,
            status__in=["trial", "active"],
        )
        .order_by("-is_default", "id")
        .first()
    )
    return owned



def _host_from_scope(scope):
    headers = dict(scope.get("headers") or [])
    raw = headers.get(b"host", b"").decode("latin-1", errors="ignore")
    return raw.split(":", 1)[0].strip().lower()


try:
    from django_tenants.middleware.main import TenantMainMiddleware
except Exception:  # pragma: no cover - django-tenants disabled in local tooling.
    TenantMainMiddleware = object


class RoleAwareTenantMainMiddleware(TenantMainMiddleware):
    """Route shared role hosts without treating a role as a tenant domain."""

    def process_request(self, request):
        connection.set_schema_to_public()
        host = self.hostname_from_request(request)
        role_key = getattr(settings, "ROLE_PANEL_DOMAIN_MAP", {}).get(host)
        if host in _shared_public_hosts():
            tenant = _default_tenant()
            if tenant is not None:
                request.tenant = tenant
                connection.set_tenant(tenant)
                self.setup_url_routing(request)
                return None
        if not role_key:
            return super().process_request(request)

        # Role subdomains are shared application entry points, not tenant
        # domains. Keep their database schema on the controlled default tenant
        # so the marketplace can safely span organizations; TenantMiddleware
        # applies the authenticated organization as the row-level boundary.
        tenant = _default_tenant()
        if tenant is None:
            return super().process_request(request)

        request.tenant = tenant
        request.role_panel_key = role_key
        connection.set_tenant(tenant)
        self.setup_url_routing(request)
        return None


class RoleAwareTenantASGIMiddleware:
    """Apply the same tenant decision to authenticated Channels connections."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if not getattr(settings, "ENABLE_DJANGO_TENANTS", False):
            return await self.inner(scope, receive, send)

        host = _host_from_scope(scope)
        role_key = getattr(settings, "ROLE_PANEL_DOMAIN_MAP", {}).get(host)
        user = scope.get("user")
        user_id = getattr(user, "pk", None) if getattr(user, "is_authenticated", False) else None

        tenant = await sync_to_async(self._activate, thread_sensitive=True)(user_id, role_key, host)
        if tenant is not None:
            scope["tenant"] = tenant
            scope["role_panel_key"] = role_key or ""
        try:
            return await self.inner(scope, receive, send)
        finally:
            await sync_to_async(connection.set_schema_to_public, thread_sensitive=True)()

    @staticmethod
    def _activate(user_id, role_key, host):
        connection.set_schema_to_public()
        if role_key or host in _shared_public_hosts():
            # WebSocket role hosts use the same shared marketplace schema as
            # HTTP. Consumer access checks still bind every operation to the
            # authenticated organization and supplier thread.
            tenant = _default_tenant()
        else:
            from .models import Domain

            domain_row = (
                Domain.objects.select_related("tenant")
                .filter(domain__iexact=host)
                .first()
            )
            tenant = domain_row.tenant if domain_row else None
        if tenant is None:
            # Keep unauthenticated handshakes on a controlled schema.
            tenant = _default_tenant()
        if tenant is not None:
            connection.set_tenant(tenant)
        return tenant
