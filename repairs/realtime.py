from __future__ import annotations

from urllib.parse import urlsplit

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction


VALID_LEVELS = {"success", "error", "warning", "info"}
EXTRA_KEYS = {
    "part_request_id",
    "seller_id",
    "sender_id",
    "unread_delta",
    "is_closed",
    "close_reason",
}


def user_group(user_id: int) -> str:
    return f"rt_user_{int(user_id)}"


def organization_group(organization_id: int) -> str:
    return f"rt_org_{int(organization_id)}"


def _safe_link(value: str) -> str:
    value = (value or "").strip()[:500]
    parsed = urlsplit(value)
    return value if not parsed.scheme and not parsed.netloc and value.startswith("/") else ""


def publish(groups, *, title, message, level="info", link="", event="notification", extra=None):
    normalized_groups = tuple(sorted({str(item)[:100] for item in groups if item}))
    if not normalized_groups:
        return
    payload = {
        "type": "notification.message",
        "event": str(event or "notification")[:50],
        "title": str(title or "اعلان جدید")[:120],
        "message": str(message or "")[:700],
        "level": level if level in VALID_LEVELS else "info",
        "link": _safe_link(link),
    }
    for key, value in (extra or {}).items():
        if key in EXTRA_KEYS:
            payload[key] = value

    def _send():
        layer = get_channel_layer()
        if layer is not None:
            for group in normalized_groups:
                async_to_sync(layer.group_send)(group, payload)

        # WebSocket handles foreground updates; standards-based Web Push keeps
        # the same notification visible while the phone/browser is in standby.
        try:
            from saas.webpush import send_to_organization, send_to_user

            tag_suffix = ""
            if payload.get("part_request_id"):
                tag_suffix += f"-{payload['part_request_id']}"
            if payload.get("seller_id"):
                tag_suffix += f"-{payload['seller_id']}"
            push_payload = {
                "title": payload["title"],
                "message": payload["message"],
                "link": payload["link"],
                "tag": f"iranfixit-{payload['event']}{tag_suffix}",
                "level": payload["level"],
            }
            user_ids = {
                int(group.removeprefix("rt_user_"))
                for group in normalized_groups
                if group.startswith("rt_user_") and group.removeprefix("rt_user_").isdigit()
            }
            organization_ids = {
                int(group.removeprefix("rt_org_"))
                for group in normalized_groups
                if group.startswith("rt_org_") and group.removeprefix("rt_org_").isdigit()
            }
            for user_id in user_ids:
                send_to_user(user_id, **push_payload)
            for organization_id in organization_ids:
                send_to_organization(organization_id, **push_payload)
        except Exception:
            # A push-provider outage must never roll back the business action.
            import logging

            logging.getLogger(__name__).exception("web push dispatch failed")

    transaction.on_commit(_send)


def publish_to_organization(organization_id, **kwargs):
    if organization_id:
        publish([organization_group(organization_id)], **kwargs)


def publish_to_user(user_id, **kwargs):
    if user_id:
        publish([user_group(user_id)], **kwargs)


def publish_part_chat_state(part_request_id, *, is_closed, close_reason="", seller_ids=None):
    if seller_ids is None:
        from .models import PartOffer, PartRequestChatMessage

        seller_ids = set(
            PartOffer.all_objects.filter(part_request_id=part_request_id)
            .values_list("seller_id", flat=True)
        )
        seller_ids.update(
            PartRequestChatMessage.all_objects.filter(
                part_request_id=part_request_id, seller_id__isnull=False
            ).values_list("seller_id", flat=True)
        )
    normalized_seller_ids = tuple(sorted({int(value) for value in seller_ids if value}))

    def _send():
        layer = get_channel_layer()
        if layer is None:
            return
        payload = {
            "type": "part_chat_state",
            "is_closed": bool(is_closed),
            "close_reason": str(close_reason or "")[:300],
        }
        for seller_id in normalized_seller_ids:
            async_to_sync(layer.group_send)(
                f"part_chat_{int(part_request_id)}_{seller_id}",
                {**payload, "seller_id": seller_id},
            )

    transaction.on_commit(_send)
