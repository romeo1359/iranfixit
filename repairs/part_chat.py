from __future__ import annotations

from dataclasses import dataclass

from django.db.models import Q
from django.core.cache import cache


CLOSED_STATUS_REASONS = {
    "fulfilled": "چت به علت موجودی شدن توسط درخواست‌کننده بسته شد.",
    "cancelled": "چت به علت لغو درخواست قطعه توسط درخواست‌کننده بسته شد.",
}

# These are the workshop roles allowed to discuss supplier offers. Keep this
# aligned with the `parts_market` capability and apply it to WebSocket,
# notifications, unread counters, and HTTP chat access.
PART_MARKET_MEMBER_ROLES = ("owner", "admin", "manager", "reception")


def platform_part_chat_enabled() -> bool:
    cache_key = "platform-part-chat-enabled-v1"
    cached = cache.get(cache_key)
    if cached is not None:
        return bool(cached)
    try:
        from saas.models import PlatformFeatureSetting
        from saas.services import public_schema_context

        with public_schema_context():
            enabled = PlatformFeatureSetting.current().part_chat_enabled
    except Exception:
        enabled = True
    cache.set(cache_key, bool(enabled), 30)
    return bool(enabled)


@dataclass(frozen=True)
class PartChatState:
    is_closed: bool
    reason: str = ""


def part_chat_state(part_request) -> PartChatState:
    if part_request is None:
        return PartChatState(True, "این درخواست قطعه در دسترس نیست.")
    reason = CLOSED_STATUS_REASONS.get(getattr(part_request, "status", ""), "")
    return PartChatState(bool(reason), reason)


def serialize_state(part_request) -> dict[str, object]:
    state = part_chat_state(part_request)
    return {"is_closed": state.is_closed, "close_reason": state.reason}


def ensure_part_chat_closed_message(part_request, *, seller_id: int, reason: str | None = None):
    from .models import PartRequestChatMessage

    state = part_chat_state(part_request)
    message = (reason or state.reason or "گفتگو بسته شد.").strip()
    row, _ = PartRequestChatMessage.all_objects.get_or_create(
        organization_id=part_request.organization_id,
        part_request_id=part_request.pk,
        seller_id=seller_id,
        is_system=True,
        message=message,
        defaults={"sender_id": None},
    )
    return row


def participant_user_ids(part_request, *, thread_seller_id, sender_user_id=None) -> set[int]:
    """Return workshop users plus exactly one supplier participant."""
    from saas.models import Organization, OrganizationMembership
    from .models import PartSeller

    targets: set[int] = set()
    organization_id = getattr(part_request, "organization_id", None)
    if organization_id:
        owner_id = Organization.objects.filter(pk=organization_id).values_list("owner_id", flat=True).first()
        if owner_id:
            targets.add(int(owner_id))
        targets.update(
            int(value) for value in OrganizationMembership.objects.filter(
                organization_id=organization_id,
                status="active",
                role__in=PART_MARKET_MEMBER_ROLES,
            ).values_list("user_id", flat=True) if value
        )

    seller_user_id = PartSeller.objects.filter(
        pk=thread_seller_id, user_id__isnull=False, is_active=True
    ).values_list("user_id", flat=True).first()
    if seller_user_id:
        targets.add(int(seller_user_id))
    if sender_user_id:
        targets.discard(int(sender_user_id))
    return targets


def unread_part_chat_summary(user) -> tuple[int, int | str, int | str]:
    """Return unread count plus the latest private request/seller thread."""
    if not platform_part_chat_enabled() or not user or not getattr(user, "is_authenticated", False) or getattr(user, "is_superuser", False):
        return 0, "", ""
    from .security import panel_role_for_user
    if panel_role_for_user(user) == "technician":
        return 0, "", ""

    from saas.models import Organization, OrganizationMembership
    from .models import PartRequestChatMessage, PartSeller

    seller = PartSeller.objects.filter(user_id=user.pk, is_active=True).first()
    if seller:
        qs = PartRequestChatMessage.all_objects.filter(seller=seller)
    else:
        organization_ids = set(Organization.objects.filter(owner_id=user.pk).values_list("id", flat=True))
        organization_ids.update(
            OrganizationMembership.objects.filter(
                user_id=user.pk,
                status="active",
                role__in=PART_MARKET_MEMBER_ROLES,
            ).values_list("organization_id", flat=True)
        )
        if not organization_ids:
            return 0, "", ""
        qs = PartRequestChatMessage.all_objects.filter(
            part_request__organization_id__in=organization_ids, seller_id__isnull=False
        )

    qs = (
        qs.exclude(sender_id=user.pk)
        .exclude(seen_by__id=user.pk)
        .exclude(part_request__status__in=CLOSED_STATUS_REASONS)
        .distinct()
    )
    count = qs.count()
    latest = qs.order_by("-created_at").values("part_request_id", "seller_id").first() or {}
    return count, latest.get("part_request_id", ""), latest.get("seller_id", "")
