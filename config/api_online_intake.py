"""Workshop-side online reception marketplace and notification API."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db.models import Prefetch, Q
from django.utils import timezone

from config.api_common import (
    ApiError,
    api_view,
    page_number,
    request_data,
    require_capability,
    require_organization,
    response,
    scalar,
)
from repairs.models import OnlineRepairLead, OnlineRepairOffer
from repairs.view_support import normalize_digits, only_digits, positive_money


def _serialize_lead(item, organization_id):
    offers = list(item.workshop_offers.all())
    own_offer = next((offer for offer in offers if offer.workshop_id == organization_id), None)
    return {
        "id": str(item.public_id),
        "status": item.status,
        # Customer identity, phone and exact address are intentionally withheld
        # until the customer accepts an offer and a connection is created.
        "customer": {"first_name": item.customer_first_name, "province": item.province, "city": item.city},
        "device": {
            "brand": item.device_brand,
            "model": item.device_model,
            "marketing_name": item.device_marketing_name,
        },
        "issues": [link.title_snapshot for link in item.lead_issues.all()],
        "issues_text": item.issues_text,
        "delivery_method": item.delivery_method,
        "estimated_range_toman": {
            "minimum": scalar(item.estimated_min_toman),
            "maximum": scalar(item.estimated_max_toman),
            "average": scalar(item.estimated_avg_toman),
        },
        "published_at": scalar(item.published_at),
        "expires_at": scalar(item.offer_expires_at),
        "can_quote": item.is_offer_window_open,
        "offers_count": len(offers),
        "my_offer": None if not own_offer else {
            "id": own_offer.pk,
            "status": own_offer.status,
            "price_min_toman": scalar(own_offer.price_min_toman),
            "price_max_toman": scalar(own_offer.price_max_toman),
            "final_price_toman": scalar(own_offer.final_price_toman),
            "updated_at": scalar(own_offer.updated_at),
        },
    }


@api_view(["GET"])
def online_intake(request):
    organization = require_organization(request, organization_type="workshop")
    require_capability(request, "repairs")
    cutoff = timezone.now() - timedelta(days=3)
    queryset = (
        OnlineRepairLead.all_objects.filter(
            status__in=["proposal_open", "priced", "customer_notified"], published_at__gte=cutoff
        )
        .prefetch_related("lead_issues", Prefetch("workshop_offers", queryset=OnlineRepairOffer.objects.all()))
        .order_by("-published_at", "-updated_at")
    )
    city = normalize_digits(request.GET.get("city") or "").strip()
    query = normalize_digits(request.GET.get("q") or "").strip()
    if city:
        queryset = queryset.filter(city__iexact=city)
    if query:
        queryset = queryset.filter(
            Q(device_brand__icontains=query) | Q(device_model__icontains=query)
            | Q(device_marketing_name__icontains=query) | Q(issues_text__icontains=query)
        )
    items, meta = page_number(request, queryset, lambda item: _serialize_lead(item, organization.pk))
    meta["workspace_id"] = organization.pk
    return response(items, meta=meta)


@api_view(["POST"])
def online_intake_offer(request, public_id):
    organization = require_organization(request, organization_type="workshop")
    require_capability(request, "repairs")
    data = request_data(request)
    lead = OnlineRepairLead.all_objects.filter(
        public_id=public_id, status__in=["proposal_open", "priced", "customer_notified"]
    ).first()
    if not lead:
        raise ApiError("online_request_not_found", "درخواست پذیرش آنلاین پیدا نشد.", 404)
    if not lead.is_offer_window_open:
        raise ApiError("offer_window_closed", "مهلت قیمت‌دهی این درخواست پایان یافته است.", 409)
    final_price = positive_money(data.get("final_price_toman"))
    price_min = positive_money(data.get("price_min_toman"))
    price_max = positive_money(data.get("price_max_toman"))
    if final_price <= 0 and (price_min <= 0 or price_max <= 0):
        raise ApiError("validation_error", "قیمت نهایی یا بازه قیمت معتبر لازم است.", 422)
    if price_min and price_max and price_max < price_min:
        price_min, price_max = price_max, price_min
    offer, created = OnlineRepairOffer.objects.update_or_create(
        lead=lead,
        workshop=organization,
        defaults={
            "created_by": request.user,
            "price_min_toman": price_min,
            "price_max_toman": price_max,
            "final_price_toman": final_price,
            "estimated_days": int(only_digits(data.get("estimated_days")) or 0),
            "warranty_days": int(only_digits(data.get("warranty_days")) or 0),
            "workshop_city": organization.city or "",
            "workshop_rating": Decimal(str((organization.metadata or {}).get("rating", 0) or 0)),
            "rating_count": int((organization.metadata or {}).get("rating_count", 0) or 0),
            "distance_km": Decimal("0") if lead.city and lead.city == organization.city else None,
            "note": normalize_digits(data.get("note") or "").strip()[:1000],
            "status": "submitted",
            "notify_after": None,
            # SMS dispatch remains an explicit server workflow; the API cannot
            # silently spend a workshop wallet balance.
            "customer_sms_requested": False,
        },
    )
    if lead.status == "proposal_open":
        OnlineRepairLead.all_objects.filter(pk=lead.pk, status="proposal_open").update(status="priced", updated_at=timezone.now())
    return response({
        "created": created,
        "offer_id": offer.pk,
        "request_id": str(lead.public_id),
        "status": offer.status,
        "display_price": offer.display_price,
        "updated_at": scalar(offer.updated_at),
    }, status=201 if created else 200)
