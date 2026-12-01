#!/usr/bin/env python3
"""PostgreSQL smoke test for physical schema and organization isolation."""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.db import connection  # noqa: E402
from django_tenants.utils import schema_context  # noqa: E402

from customers.models import Customer  # noqa: E402
from saas.context import reset_current_organization_id, set_current_organization_id  # noqa: E402
from saas.models import Organization  # noqa: E402


def create_customer(schema_name: str, organization: Organization, *, name: str, phone: str) -> None:
    with schema_context(schema_name):
        token = set_current_organization_id(organization.pk)
        try:
            Customer.objects.create(
                organization=organization,
                name=name,
                phone=phone,
            )
        finally:
            reset_current_organization_id(token)


def customer_names(schema_name: str, organization: Organization) -> set[str]:
    with schema_context(schema_name):
        token = set_current_organization_id(organization.pk)
        try:
            return set(Customer.objects.values_list("name", flat=True))
        finally:
            reset_current_organization_id(token)


def main() -> None:
    if connection.vendor != "postgresql":
        raise RuntimeError("tenant_schema_smoke.py requires PostgreSQL.")

    suffix = uuid.uuid4().hex[:10]
    org_a = Organization.objects.create(
        name=f"Tenant smoke A {suffix}",
        slug=f"tenant-smoke-a-{suffix}",
        schema_name=f"tenant_smoke_a_{suffix}",
        status="active",
    )
    org_b = Organization.objects.create(
        name=f"Tenant smoke B {suffix}",
        slug=f"tenant-smoke-b-{suffix}",
        schema_name=f"tenant_smoke_b_{suffix}",
        status="active",
    )

    create_customer(org_a.schema_name, org_a, name="Only tenant A", phone=f"0912{suffix[:7]}")
    create_customer(org_b.schema_name, org_b, name="Only tenant B", phone=f"0935{suffix[:7]}")

    names_a = customer_names(org_a.schema_name, org_a)
    names_b = customer_names(org_b.schema_name, org_b)

    assert names_a == {"Only tenant A"}, f"Unexpected tenant A data: {names_a!r}"
    assert names_b == {"Only tenant B"}, f"Unexpected tenant B data: {names_b!r}"
    assert "Only tenant B" not in names_a
    assert "Only tenant A" not in names_b

    print("PostgreSQL tenant schema isolation smoke test passed.")


if __name__ == "__main__":
    main()
