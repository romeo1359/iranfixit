"""Unified, tenant-aware notification feed for web and future mobile clients."""
from __future__ import annotations

from datetime import timedelta

from django.db.models import F
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from config.api_common import ApiError, api_view, require_authenticated, response, scalar
from repairs.models import (
    AuctionBid,
    InventoryPart,
    OnlineRepairLead,
    OnlineRepairOffer,
    PartOffer,
    PartRequest,
    RepairNotification,
)
from repairs.parts_views import _seller_profile_for_user
from repairs.security import panel_capabilities_for_user
from saas.models import AuctionValuationAssignment
from saas.services import public_schema_context


def _since_value(request):
    raw = str(request.GET.get("since") or "").strip()
    if not raw:
        return timezone.now() - timedelta(days=30)
    value = parse_datetime(raw)
    if value is None:
        raise ApiError("since_invalid", "پارامتر since باید تاریخ ISO-8601 باشد.", 400)
    if timezone.is_naive(value):
        value = timezone.make_aware(value, timezone.get_current_timezone())
    return value


@api_view(["GET"])
def notifications(request):
    user = require_authenticated(request)
    organization = getattr(request, "organization", None)
    capabilities = panel_capabilities_for_user(user)
    since = _since_value(request)
    try:
        limit = min(max(int(request.GET.get("limit", 50)), 1), 100)
    except (TypeError, ValueError) as exc:
        raise ApiError("limit_invalid", "مقدار limit معتبر نیست.", 400) from exc
    events = []

    if organization:
        rows = RepairNotification.all_objects.filter(
            organization_id=organization.pk, created_at__gt=since
        ).select_related("repair").order_by("-created_at")[:limit]
        events.extend({
            "id": f"repair-notification:{row.pk}",
            "source": "repair",
            "type": row.kind,
            "title": row.get_kind_display(),
            "message": row.message,
            "status": row.delivery_status,
            "channel": row.channel,
            "link": row.link,
            "is_read": row.is_read,
            "created_at": scalar(row.created_at),
        } for row in rows)

        offers = OnlineRepairOffer.objects.filter(
            workshop_id=organization.pk, updated_at__gt=since
        ).select_related("lead").order_by("-updated_at")[:limit]
        events.extend({
            "id": f"online-offer:{row.pk}",
            "source": "online_intake",
            "type": "offer_status",
            "title": "وضعیت پیشنهاد پذیرش آنلاین",
            "message": f"پیشنهاد {row.display_price} برای {row.lead.device_brand} {row.lead.device_model}: {row.get_status_display()}",
            "status": row.status,
            "link": f"/api/v1/online-intake/{row.lead.public_id}/offers/",
            "created_at": scalar(row.updated_at),
        } for row in offers)

        low_stock = InventoryPart.all_objects.filter(
            organization_id=organization.pk,
            is_active=True,
            quantity__lte=F("min_stock"),
            updated_at__gt=since,
        ).select_related("master_item").order_by("-updated_at")[:limit]
        events.extend({
            "id": f"inventory-low:{row.pk}",
            "source": "inventory",
            "type": "low_stock" if row.quantity else "out_of_stock",
            "title": "هشدار موجودی قطعه",
            "message": f"موجودی {row.name} به {row.quantity} رسیده است.",
            "status": "out" if not row.quantity else "low",
            "link": "/api/v1/inventory/alerts/",
            "created_at": scalar(row.updated_at),
        } for row in low_stock)

        if getattr(organization, "organization_type", "") == "workshop":
            online_rows = OnlineRepairLead.all_objects.filter(
                status__in=["proposal_open", "priced", "customer_notified"],
                updated_at__gt=since,
            ).order_by("-updated_at")[:limit]
            events.extend({
                "id": f"online-intake:{row.public_id}",
                "source": "online_intake",
                "type": "new_request",
                "title": "درخواست پذیرش آنلاین",
                "message": f"درخواست قیمت برای {row.device_brand} {row.device_model} در {row.city} ثبت شده است.",
                "status": row.status,
                "link": "/api/v1/online-intake/",
                "created_at": scalar(row.updated_at),
            } for row in online_rows)

        auction_bids = AuctionBid.all_objects.filter(
            auction__seller_user_id=user.pk,
            created_at__gt=since,
        ).select_related("auction").order_by("-created_at")[:limit]
        events.extend({
            "id": f"auction-bid:{row.pk}",
            "source": "auction",
            "type": "new_bid",
            "title": "پیشنهاد جدید مزایده",
            "message": f"برای {row.auction.title} پیشنهاد {row.amount} تومان ثبت شد.",
            "status": row.auction.status,
            "link": f"/api/v1/auctions/{row.auction.public_id}/",
            "created_at": scalar(row.created_at),
        } for row in auction_bids)

        with public_schema_context():
            assignments = list(AuctionValuationAssignment.objects.filter(
                assigned_organization_id=organization.pk, updated_at__gt=since
            ).order_by("-updated_at")[:limit])
        events.extend({
            "id": f"auction-valuation:{row.public_id}",
            "source": "auction",
            "type": "valuation_assignment",
            "title": "ارجاع کارشناسی مزایده",
            "message": "یک دستگاه برای کارشناسی قیمت به تعمیرگاه ارجاع شده است.",
            "status": row.status,
            "link": "/repairs/auction/valuation-requests/",
            "created_at": scalar(row.updated_at),
        } for row in assignments)

    if capabilities.get("role") == "seller":
        seller = _seller_profile_for_user(user)
        if seller:
            offers = PartOffer.all_objects.filter(seller=seller, updated_at__gt=since).select_related("part_request").order_by("-updated_at")[:limit]
            events.extend({
                "id": f"part-offer:{row.pk}",
                "source": "supplier",
                "type": "part_offer_status",
                "title": "وضعیت پیشنهاد قطعه",
                "message": f"{row.part_request.part_name}: {row.get_status_display()}",
                "status": row.status,
                "link": "/api/v1/supplier/part-requests/",
                "created_at": scalar(row.updated_at),
            } for row in offers)
            requests = PartRequest.all_objects.filter(
                status__in=["open", "quoted"], updated_at__gt=since
            ).order_by("-updated_at")[:limit]
            events.extend({
                "id": f"part-request:{row.pk}",
                "source": "supplier",
                "type": "new_part_request",
                "title": "درخواست جدید قطعه",
                "message": f"{row.quantity} عدد {row.part_name} درخواست شده است.",
                "status": row.status,
                "link": "/api/v1/supplier/part-requests/",
                "created_at": scalar(row.updated_at),
            } for row in requests)

    if organization and getattr(organization, "organization_type", "") == "workshop" and capabilities.get("repairs"):
        from devices.models import ImeiReport, ImeiTheftSighting
        from repairs.view_support import normalize_phone
        from saas.models import AccountProfile

        sightings = ImeiTheftSighting.objects.filter(
            operator_user_id=user.pk, created_at__gt=since
        ).order_by("-created_at")[:limit]
        events.extend({
            "id": f"theft-sighting:{row.pk}",
            "source": "theft",
            "type": "sighting_status",
            "title": "گزارش مشاهدهٔ گوشی سرقتی",
            "message": f"IMEI {str(row.imei)[:4]}•••••••{str(row.imei)[-4:]} — {row.get_status_display()}",
            "status": row.status,
            "is_read": row.status != "open",
            "link": "/api/v1/workshop/theft/",
            "created_at": scalar(row.created_at),
        } for row in sightings)

        profile = AccountProfile.objects.filter(user_id=user.pk).only("phone").first()
        phone = normalize_phone(getattr(profile, "phone", ""))
        if phone:
            reports = ImeiReport.objects.filter(
                report_type=ImeiReport.THEFT, reporter_phone=phone, created_at__gt=since,
            ).order_by("-created_at")[:limit]
            events.extend({
                "id": f"theft-report:{row.pk}",
                "source": "theft",
                "type": "owner_report_status",
                "title": "وضعیت گزارش سرقت شما",
                "message": f"IMEI {str(row.imei)[:4]}•••••••{str(row.imei)[-4:]} — {row.get_approval_status_display()}",
                "status": row.approval_status,
                "is_read": False,
                "link": "/api/v1/workshop/theft/",
                "created_at": scalar(row.created_at),
            } for row in reports)

    events.sort(key=lambda item: item["created_at"] or "", reverse=True)
    events = events[:limit]
    next_since = events[0]["created_at"] if events else scalar(since)
    return response(events, meta={
        "limit": limit,
        "returned": len(events),
        "next_since": next_since,
        "workspace_id": getattr(organization, "pk", None),
    })
