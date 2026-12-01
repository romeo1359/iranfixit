from __future__ import annotations

import json
import logging
from collections.abc import Iterable

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from .models import WebPushSubscription

logger = logging.getLogger(__name__)


def is_configured() -> bool:
    return bool(
        getattr(settings, "WEB_PUSH_ENABLED", False)
        and getattr(settings, "VAPID_PUBLIC_KEY", "")
        and getattr(settings, "VAPID_PRIVATE_KEY", "")
    )


def _safe_url(value: str) -> str:
    value = str(value or "").strip()[:500]
    return value if value.startswith("/") and not value.startswith("//") else "/panel/"


def _payload(*, title: str, message: str, link: str = "", tag: str = "iranfixit", level: str = "info") -> str:
    return json.dumps(
        {
            "title": str(title or "اعلان جدید")[:120],
            "body": str(message or "")[:700],
            "url": _safe_url(link),
            "tag": str(tag or "iranfixit")[:120],
            "level": str(level or "info")[:20],
            "icon": "/favicon.ico",
            "badge": "/favicon.ico",
            "dir": "rtl",
            "lang": "fa",
        },
        ensure_ascii=False,
    )


def _send_rows(rows: Iterable[WebPushSubscription], *, title: str, message: str, link: str = "", tag: str = "iranfixit", level: str = "info") -> None:
    if not is_configured():
        return
    try:
        from pywebpush import WebPushException, webpush
    except Exception:
        logger.exception("pywebpush is unavailable")
        return

    data = _payload(title=title, message=message, link=link, tag=tag, level=level)
    claims = {"sub": getattr(settings, "VAPID_CLAIMS_SUBJECT", "mailto:support@localhost")}
    private_key = getattr(settings, "VAPID_PRIVATE_KEY", "")
    for row in rows:
        subscription = {
            "endpoint": row.endpoint,
            "keys": {"p256dh": row.p256dh, "auth": row.auth},
        }
        try:
            webpush(
                subscription_info=subscription,
                data=data,
                vapid_private_key=private_key,
                vapid_claims=claims,
                ttl=300,
                timeout=6,
            )
        except WebPushException as exc:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            row.failure_count = min(row.failure_count + 1, 65535)
            row.last_failure_at = timezone.now()
            if status_code in {404, 410} or row.failure_count >= 5:
                row.is_active = False
            row.save(update_fields=["failure_count", "last_failure_at", "is_active", "updated_at"])
            logger.warning("web push failed endpoint=%s status=%s", row.endpoint[:80], status_code)
        except Exception:
            logger.exception("unexpected web push error endpoint=%s", row.endpoint[:80])
        else:
            row.failure_count = 0
            row.last_success_at = timezone.now()
            row.save(update_fields=["failure_count", "last_success_at", "updated_at"])


def send_to_users(user_ids: Iterable[int], **payload) -> None:
    ids = {int(value) for value in user_ids if value}
    if not ids:
        return
    rows = WebPushSubscription.objects.filter(user_id__in=ids, is_active=True).only(
        "id", "endpoint", "p256dh", "auth", "failure_count", "is_active"
    )
    _send_rows(rows, **payload)


def send_to_user(user_id: int, **payload) -> None:
    send_to_users([user_id], **payload)


def send_to_organization(organization_id: int, **payload) -> None:
    if not organization_id:
        return
    from .models import Organization, OrganizationMembership

    user_ids = set(
        OrganizationMembership.objects.filter(
            organization_id=organization_id, status="active"
        ).values_list("user_id", flat=True)
    )
    owner_id = Organization.objects.filter(pk=organization_id).values_list("owner_id", flat=True).first()
    if owner_id:
        user_ids.add(owner_id)
    rows = WebPushSubscription.objects.filter(
        Q(user_id__in=user_ids) | Q(organization_id=organization_id),
        is_active=True,
    ).distinct().only("id", "endpoint", "p256dh", "auth", "failure_count", "is_active")
    _send_rows(rows, **payload)
