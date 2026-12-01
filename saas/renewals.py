from __future__ import annotations

import hashlib
from django.utils import timezone

from .models import OrganizationModuleSubscription, Subscription


def renewal_expiry_snapshot(organization, *, now=None):
    now = now or timezone.now()
    latest_subscription = (
        Subscription.objects.filter(organization=organization)
        .select_related("plan")
        .order_by("-ends_at", "-id")
        .first()
    )
    expired_subscription = None
    if latest_subscription and latest_subscription.ends_at < now and latest_subscription.status != "cancelled":
        expired_subscription = latest_subscription
    expired_modules = list(
        OrganizationModuleSubscription.objects.filter(
            organization=organization,
            ends_at__isnull=False,
            ends_at__lt=now,
        )
        .exclude(status="cancelled")
        .select_related("module")
        .order_by("ends_at", "id")
    )
    parts = []
    if expired_subscription:
        parts.append(f"subscription:{expired_subscription.pk}:{expired_subscription.ends_at.isoformat()}")
    parts.extend(f"module:{row.pk}:{row.ends_at.isoformat()}" for row in expired_modules)
    raw = "|".join(parts)
    fingerprint = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32] if raw else ""
    return {
        "expired_subscription": expired_subscription,
        "expired_modules": expired_modules,
        "fingerprint": fingerprint,
        "has_expiry": bool(parts),
    }
