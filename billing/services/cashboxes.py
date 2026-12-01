"""Tenant-safe setup helpers for cash boxes used by finance workflows."""

from django.db import IntegrityError, transaction

from billing.models import CashBox
from saas.models import Organization


def ensure_active_cashbox(organization):
    """Return a usable cash box for a workshop without fabricating a balance.

    Existing active boxes are preserved; one is made default only when the
    tenant currently has no active default. A missing box is created with a
    zero opening balance, so this never creates a cash receipt or ledger entry.
    The organization row serializes concurrent first-use requests.
    """
    organization_id = getattr(organization, "pk", organization)
    if not organization_id:
        return None

    try:
        with transaction.atomic():
            Organization.objects.select_for_update().get(pk=organization_id)
            boxes = CashBox.all_objects.filter(organization_id=organization_id, is_active=True)
            default_box = boxes.filter(is_default=True).first()
            if default_box:
                return default_box

            existing_box = boxes.order_by("id").first()
            if existing_box:
                CashBox.all_objects.filter(pk=existing_box.pk).update(is_default=True)
                existing_box.is_default = True
                return existing_box

            base_title = "صندوق اصلی"
            title = base_title
            suffix = 2
            while CashBox.all_objects.filter(organization_id=organization_id, title=title).exists():
                title = f"{base_title} ({suffix})"
                suffix += 1
            return CashBox.all_objects.create(
                organization_id=organization_id,
                title=title,
                opening_balance=0,
                is_default=True,
                is_active=True,
            )
    except IntegrityError:
        # A concurrent settings operation may win the unique-default race.
        return CashBox.all_objects.filter(
            organization_id=organization_id,
            is_active=True,
        ).order_by("-is_default", "id").first()
