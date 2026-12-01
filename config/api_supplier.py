"""Tenant-safe supplier marketplace API."""
from __future__ import annotations

from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone

from config.api_common import (
    ApiError,
    api_view,
    page_number,
    request_data,
    require_authenticated,
    response,
    scalar,
)
from repairs.models import PartOffer, PartRequest, RepairNotification
from repairs.parts_views import (
    _decorate_part_request_for_market,
    _seller_profile_for_user,
    _supplier_location,
    _supplier_organization_for_seller,
)
from repairs.security import panel_capabilities_for_user
from repairs.view_support import normalize_digits, only_digits, positive_money
from saas.services import active_module_codes_for


def _supplier_context(request):
    user = require_authenticated(request)
    capabilities = panel_capabilities_for_user(user)
    support_org = getattr(request, "organization", None)
    support_mode = bool(
        user.is_superuser and support_org and getattr(support_org, "organization_type", "") == "supplier"
    )
    if capabilities.get("role") != "seller" and not support_mode:
        raise ApiError("supplier_required", "این API فقط برای پنل تأمین‌کننده است.", 403)
    seller_user = support_org.owner if support_mode and support_org.owner_id else user
    seller = _seller_profile_for_user(seller_user)
    if not seller:
        raise ApiError("supplier_profile_required", "پروفایل تأمین‌کننده فعال نیست.", 403)
    organization = _supplier_organization_for_seller(seller)
    if not organization or organization.status not in {"trial", "active"}:
        raise ApiError("supplier_workspace_inactive", "فضای کاری تأمین‌کننده فعال نیست.", 403)
    return seller, organization


def _serialize_request(item, seller_location):
    _decorate_part_request_for_market(item, seller_location=seller_location)
    my_offer = next((offer for offer in item.offers.all() if offer.seller_id == seller_location["seller_id"]), None)
    return {
        "id": item.pk,
        "status": item.status,
        "part": {
            "name": item.part_name,
            "category": item.part_category_display,
            "quantity": item.quantity,
            "brand": item.device_brand,
            "model": item.device_model,
            "color": item.color,
            "quality": item.quality,
        },
        "urgency": item.urgency,
        "max_budget_toman": scalar(item.max_budget),
        "location": {"province": item.request_province, "city": item.request_city, "match": item.region_label},
        "offers_count": item.available_count,
        "created_at": scalar(item.created_at),
        "my_offer": None if not my_offer else {
            "id": my_offer.pk,
            "unit_price_toman": scalar(my_offer.unit_price),
            "quantity_available": my_offer.quantity_available,
            "status": my_offer.status,
            "updated_at": scalar(my_offer.updated_at),
        },
    }


@api_view(["GET"])
def supplier_profile(request):
    seller, organization = _supplier_context(request)
    return response({
        "id": seller.pk,
        "name": seller.name,
        "phone": seller.phone,
        "email": seller.email,
        "location": {"province": seller.province, "city": seller.city, "address": seller.address},
        "working_hours": seller.working_hours,
        "description": seller.store_description,
        "is_open_for_visits": seller.is_open_for_visits,
        "completed_sales_count": seller.completed_sales_count,
        "trust_score": seller.trust_score,
        "workspace": {"id": organization.pk, "name": organization.name, "status": organization.status},
    })


@api_view(["GET"])
def supplier_part_requests(request):
    seller, organization = _supplier_context(request)
    queryset = (
        PartRequest.all_objects.filter(status__in=["open", "quoted", "accepted", "waiting_dispatch", "dispatched"])
        .select_related("organization", "repair")
        .prefetch_related(Prefetch("offers", queryset=PartOffer.all_objects.select_related("seller")))
        .order_by("-created_at")
    )
    status = str(request.GET.get("status") or "").strip()
    query = normalize_digits(request.GET.get("q") or "").strip()
    if status:
        queryset = queryset.filter(status=status)
    if query:
        queryset = queryset.filter(part_name__icontains=query)
    location = _supplier_location(seller, organization) | {"seller_id": seller.pk}
    items, meta = page_number(request, queryset, lambda item: _serialize_request(item, location))
    return response(items, meta=meta)


@api_view(["POST"])
def supplier_offer(request, request_id):
    seller, organization = _supplier_context(request)
    data = request_data(request)
    part_request = PartRequest.all_objects.select_related("organization", "repair").filter(pk=request_id).first()
    if not part_request:
        raise ApiError("part_request_not_found", "درخواست قطعه پیدا نشد.", 404)
    if not part_request.is_open_for_offers:
        raise ApiError("part_request_closed", "این درخواست برای پیشنهاد باز نیست.", 409)
    unit_price = positive_money(data.get("unit_price"))
    quantity_digits = only_digits(data.get("quantity_available"))
    quantity = int(quantity_digits) if quantity_digits else 0
    if unit_price <= 0:
        raise ApiError("validation_error", "قیمت واحد معتبر نیست.", 422, {"unit_price": "باید بزرگ‌تر از صفر باشد."})
    if quantity <= 0:
        raise ApiError("validation_error", "تعداد قابل تأمین معتبر نیست.", 422, {"quantity_available": "باید بزرگ‌تر از صفر باشد."})
    shipping_method = str(data.get("shipping_method") or "pickup")
    if shipping_method not in dict(PartOffer.SHIPPING_METHOD):
        raise ApiError("validation_error", "روش ارسال معتبر نیست.", 422)
    if shipping_method == "courier" and "courier" not in active_module_codes_for(organization):
        raise ApiError("module_required", "برای ارسال با پیک، ماژول پیک تأمین‌کننده باید فعال باشد.", 403)
    decorated = _decorate_part_request_for_market(part_request, seller_location=_supplier_location(seller, organization))
    location_known = bool(decorated.request_city and organization.city)
    if shipping_method in {"pickup", "courier"} and location_known and decorated.region_rank != 0:
        raise ApiError("shipping_method_not_allowed", "تحویل حضوری یا پیک فقط برای تعمیرگاه هم‌شهر مجاز است.", 422)
    with transaction.atomic():
        offer, created = PartOffer.all_objects.update_or_create(
            part_request=part_request,
            seller=seller,
            defaults={
                "organization_id": part_request.organization_id,
                "unit_price": unit_price,
                "shipping_cost": positive_money(data.get("shipping_cost")),
                "quantity_available": quantity,
                "quality": data.get("quality") if data.get("quality") in dict(PartOffer.QUALITY) else "any",
                "manufacturer": normalize_digits(data.get("manufacturer") or "").strip(),
                "part_model": normalize_digits(data.get("part_model") or "").strip(),
                "color": normalize_digits(data.get("color") or "").strip(),
                "delivery_speed": data.get("delivery_speed") if data.get("delivery_speed") in dict(PartOffer.DELIVERY_SPEED) else "today",
                "delivery_date": normalize_digits(data.get("delivery_date") or "").strip(),
                "shipping_method": shipping_method,
                "delivery_time": normalize_digits(data.get("delivery_time") or "").strip(),
                "warranty_days": int(only_digits(data.get("warranty_days")) or 0),
                "note": normalize_digits(data.get("note") or "").strip()[:1000],
                "status": "pending",
            },
        )
        PartRequest.all_objects.filter(pk=part_request.pk, status="open").update(status="quoted", updated_at=timezone.now())
        notification = RepairNotification(
            organization_id=part_request.organization_id,
            repair=part_request.repair,
            kind="part_offer_received",
            channel="internal",
            recipient="مدیریت تعمیرگاه",
            message=f"پیشنهاد جدید {seller.name} برای {part_request.part_name} ثبت شد.",
            delivery_status="manual_done",
            is_sent=True,
            sent_at=timezone.now(),
        )
        notification.skip_auto_organization = True
        notification.save()
    return response({
        "created": created,
        "offer_id": offer.pk,
        "request_id": part_request.pk,
        "status": offer.status,
        "unit_price_toman": scalar(offer.unit_price),
        "total_price_toman": scalar(offer.total_price),
    }, status=201 if created else 200)
