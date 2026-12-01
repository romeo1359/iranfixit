from __future__ import annotations

from django.db import models

from .context import get_current_organization_id, tenant_filter_enabled


class TenantQuerySet(models.QuerySet):
    def for_organization(self, organization):
        organization_id = getattr(organization, "pk", organization)
        return self.filter(organization_id=organization_id)


class TenantManager(models.Manager.from_queryset(TenantQuerySet)):
    """Default manager that scopes tenant-owned records to the current organization."""

    use_in_migrations = False

    def get_queryset(self):
        queryset = super().get_queryset()
        if not tenant_filter_enabled():
            return queryset
        organization_id = get_current_organization_id()
        if organization_id:
            return queryset.filter(organization_id=organization_id)
        return queryset.none()

    def _with_organization(self, kwargs):
        organization_id = get_current_organization_id()
        if organization_id and not kwargs.get("organization") and not kwargs.get("organization_id"):
            kwargs["organization_id"] = organization_id
        return kwargs

    def create(self, **kwargs):
        return super().create(**self._with_organization(kwargs))

    def get_or_create(self, defaults=None, **kwargs):
        kwargs = self._with_organization(kwargs)
        return super().get_or_create(defaults=defaults, **kwargs)

    def update_or_create(self, defaults=None, create_defaults=None, **kwargs):
        kwargs = self._with_organization(kwargs)
        return super().update_or_create(defaults=defaults, create_defaults=create_defaults, **kwargs)
