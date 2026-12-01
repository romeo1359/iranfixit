"""Public auction catalogue and authenticated bidding contracts."""
from __future__ import annotations

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from config.api_common import (
    ApiError,
    absolute_url,
    api_view,
    page_number,
    request_data,
    require_authenticated,
    response,
    scalar,
)
from repairs.auction_views import _auction_account_profile, _auction_user_is_owner
from repairs.models import AuctionBid, AuctionItem
from repairs.public_site_views import client_ip_address
from repairs.view_support import normalize_digits, normalize_phone, positive_money, is_valid_iranian_national_code


PUBLIC_STATUSES = {"open", "closed", "sold"}


def _serialize_auction(request, item, *, detail=False):
    primary = next(iter(item.images.all()), None)
    data = {
        "id": str(item.public_id),
        "title": item.title,
        "source_type": item.source_type,
        "sale_purpose": item.sale_purpose,
        "hamta_transfer_confirmed": bool(item.hamta_transfer_confirmed),
        "status": item.status,
        "device": {
            "brand": item.device_brand,
            "model": item.device_model,
            "condition": item.device_condition,
            "power_status": item.power_status,
            "color": item.color,
            "storage": item.storage_capacity,
            "ram": item.ram_capacity,
        },
        "location": {"province": item.seller_province, "city": item.seller_city},
        "base_price_toman": scalar(item.base_price),
        "current_bid_toman": scalar(item.current_bid),
        "minimum_bid_toman": scalar(item.minimum_public_bid),
        "bid_count": int(getattr(item, "bid_total", item.public_bid_count)),
        "starts_at": scalar(item.starts_at),
        "ends_at": scalar(item.ends_at),
        "published_at": scalar(item.published_at),
        "view_count": item.view_count,
        "primary_image": absolute_url(request, primary.image.url) if primary and primary.image else "",
    }
    if detail:
        data.update({
            "description": item.description,
            "issue": {
                "type": item.issue_type,
                "description": item.issue_description,
                "required_parts": item.required_parts,
                "healthy_parts": item.healthy_parts,
            },
            "bundle_contents": item.bundle_contents,
            "box_contents": item.box_contents,
            "warranty_status": item.warranty_status,
            "expert_price_toman": scalar(item.expert_price),
            "images": [
                {
                    "type": image.image_type,
                    "caption": image.caption,
                    "url": absolute_url(request, image.image.url) if image.image else "",
                }
                for image in item.images.all()
            ],
        })
    return data


@api_view(["GET"])
def auctions(request):
    now = timezone.now()
    AuctionItem.objects.filter(status="open", ends_at__isnull=False, ends_at__lte=now).update(status="closed", ended_at=now)
    queryset = (
        AuctionItem.objects.exclude(status="draft")
        .select_related("organization")
        .prefetch_related("images")
        .annotate(bid_total=Count("bids"))
    )
    status = str(request.GET.get("status") or "").strip()
    query = normalize_digits(request.GET.get("q") or "").strip()
    if status:
        if status not in PUBLIC_STATUSES:
            raise ApiError("status_invalid", "وضعیت مزایده معتبر نیست.", 400)
        queryset = queryset.filter(status=status)
    if query:
        queryset = queryset.filter(
            Q(title__icontains=query) | Q(device_brand__icontains=query)
            | Q(device_model__icontains=query) | Q(seller_city__icontains=query)
        )
    for field in ("province", "city", "brand"):
        value = normalize_digits(request.GET.get(field) or "").strip()
        if value:
            queryset = queryset.filter(**{f"seller_{field}__iexact": value} if field != "brand" else {"device_brand__iexact": value})
    ordering = {
        "newest": ("-created_at",),
        "ending": ("ends_at", "-updated_at"),
        "popular": ("-view_count", "-bid_total", "-updated_at"),
        "price_low": ("current_bid", "base_price", "-updated_at"),
        "price_high": ("-current_bid", "-base_price", "-updated_at"),
    }.get(str(request.GET.get("sort") or "newest"), ("-created_at",))
    queryset = queryset.order_by(*ordering)
    items, meta = page_number(request, queryset, lambda item: _serialize_auction(request, item))
    return response(items, meta=meta)


@api_view(["GET"])
def auction_detail(request, public_id):
    item = (
        AuctionItem.objects.exclude(status="draft")
        .prefetch_related("images")
        .annotate(bid_total=Count("bids"))
        .filter(public_id=public_id)
        .first()
    )
    if not item:
        raise ApiError("auction_not_found", "مزایده پیدا نشد.", 404)
    return response(_serialize_auction(request, item, detail=True))


@api_view(["POST"])
def auction_bid(request, public_id):
    user = require_authenticated(request)
    data = request_data(request)
    profile = _auction_account_profile(user)
    if not profile:
        raise ApiError("active_profile_required", "برای پیشنهاد قیمت، پروفایل فعال لازم است.", 403)
    if not is_valid_iranian_national_code(getattr(profile, "national_code", "")):
        raise ApiError("verified_identity_required", "برای شرکت در مزایده، کد ملی معتبر در پروفایل لازم است.", 403)
    amount = positive_money(data.get("amount"))
    note = normalize_digits(data.get("note") or "").strip()[:260]
    phone = normalize_phone(profile.phone or user.get_username())
    name = profile.full_name
    if not phone:
        raise ApiError("phone_required", "شماره موبایل حساب کامل نیست.", 422)
    with transaction.atomic():
        item = AuctionItem.objects.select_for_update().filter(public_id=public_id).first()
        if not item or item.status == "draft":
            raise ApiError("auction_not_found", "مزایده پیدا نشد.", 404)
        now = timezone.now()
        if item.status != "open" or (item.starts_at and item.starts_at > now) or (item.ends_at and item.ends_at <= now):
            raise ApiError("auction_not_open", "این مزایده اکنون برای پیشنهاد باز نیست.", 409)
        if _auction_user_is_owner(user, item, profile):
            raise ApiError("owner_cannot_bid", "مالک مزایده نمی‌تواند روی آگهی خود پیشنهاد ثبت کند.", 403)
        if amount < item.minimum_public_bid:
            raise ApiError(
                "bid_too_low", "مبلغ پیشنهاد از حداقل مجاز کمتر است.", 422,
                {"minimum_bid_toman": scalar(item.minimum_public_bid)},
            )
        bid = AuctionBid.objects.create(
            auction=item,
            bidder_user=user,
            bidder_name=name,
            bidder_phone=phone,
            amount=amount,
            note=note,
            ip_address=client_ip_address(request),
            user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:260],
        )
        item.current_bid = amount
        item.bidder_name = name
        item.bidder_phone = phone
        item.save(update_fields=["current_bid", "bidder_name", "bidder_phone", "updated_at"])
    return response({
        "bid_id": bid.pk,
        "auction_id": str(item.public_id),
        "amount_toman": scalar(bid.amount),
        "next_minimum_bid_toman": scalar(item.minimum_public_bid),
        "created_at": scalar(bid.created_at),
    }, status=201)
