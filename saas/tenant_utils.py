from __future__ import annotations

import re
from uuid import UUID

_SCHEMA_RE = re.compile(r"[^a-z0-9_]+")


def _safe_slug(value: str) -> str:
    value = (value or "").strip().lower().replace("-", "_")
    value = _SCHEMA_RE.sub("_", value)
    value = re.sub(r"_+", "_", value).strip("_")
    if not value or not value[0].isalpha():
        value = f"tenant_{value or 'org'}"
    return value[:50].strip("_") or "tenant_org"


def make_schema_name(organization) -> str:
    """Return a deterministic PostgreSQL-safe tenant schema name.

    Persian slugs and names are not valid django-tenants schema identifiers, so
    schema names are based on the UUID when possible and fall back to pk/name.
    """
    public_id = getattr(organization, "public_id", None)
    if public_id:
        if isinstance(public_id, UUID):
            return f"org_{public_id.hex[:24]}"
        raw = str(public_id).replace("-", "")[:24]
        if raw:
            return _safe_slug(f"org_{raw}")
    pk = getattr(organization, "pk", None)
    if pk:
        return f"org_{pk}"
    return _safe_slug(getattr(organization, "slug", "") or getattr(organization, "name", "") or "tenant")


def default_domain_for_organization(organization, base_domain: str = "localhost") -> str:
    schema = getattr(organization, "schema_name", "") or make_schema_name(organization)
    base_domain = (base_domain or "localhost").strip().strip(".")
    return f"{schema}.{base_domain}"
