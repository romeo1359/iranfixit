"""Workshop-scoped operational endpoints for the native mobile client."""
from __future__ import annotations

from django.db.models import Count, Q, Sum
from django.utils import timezone

from config.api_common import ApiError, api_view, page_number, request_data, require_capability, require_organization, response, scalar
from devices.models import ImeiReport, ImeiTheftSighting
from repairs.models import Repair
from repairs.view_support import normalize_phone
from saas.models import AccountProfile, Subscription


REPAIR_BUCKETS = {
    "working": ("در حال اقدام", ["received", "checking", "repairing", "outsourced"]),
    "ready": ("آماده تحویل", ["done"]),
    "waiting_part": ("منتظر قطعه", ["waiting_part"]),
    "waiting_coordination": ("منتظر هماهنگی", ["waiting_coordination"]),
    "archive": ("بایگانی", ["delivered", "returned"]),
}


def _workshop_access(request):
    organization = require_organization(request, organization_type="workshop")
    capabilities = require_capability(request, "repairs")
    return organization, capabilities


@api_view(["GET"])
def dashboard_summary(request):
    """Small, tenant-bounded dashboard payload; financial details are capability-gated."""
    organization = require_organization(request, organization_type="workshop")
    capabilities = require_capability(request, "dashboard")
    today = timezone.localdate()
    can_view_repairs = bool(capabilities.get("repairs") or request.user.is_superuser)
    buckets = None
    if can_view_repairs:
        repairs = Repair.all_objects.filter(organization_id=organization.pk)
        buckets = repairs.aggregate(
            working=Count("id", filter=Q(status__in=REPAIR_BUCKETS["working"][1])),
            ready=Count("id", filter=Q(status="done")),
            waiting_part=Count("id", filter=Q(status="waiting_part")),
            waiting_coordination=Count("id", filter=Q(status="waiting_coordination")),
            archive=Count("id", filter=Q(status__in=REPAIR_BUCKETS["archive"][1])),
        )
    can_view_finance = bool(capabilities.get("finance") or capabilities.get("reports") or request.user.is_superuser)
    finance = {
        "visible": can_view_finance,
        "sms_wallet_enabled": False,
        "sms_credit_toman": None,
        "sms_plan_quota": None,
        "panel_expires_at": None,
        "panel_days_left": None,
        "checks_in_way_count": None,
        "checks_in_way_amount_toman": None,
    }
    if can_view_finance:
        from billing.models import Check

        now = timezone.now()
        subscription = Subscription.objects.filter(
            organization_id=organization.pk,
            status__in=["trial", "active"],
            starts_at__lte=now,
            ends_at__gte=now,
        ).select_related("plan").order_by("-ends_at", "-id").first()
        if not subscription:
            subscription = Subscription.objects.filter(organization_id=organization.pk).select_related("plan").order_by("-ends_at", "-id").first()
        plan_code = getattr(getattr(subscription, "plan", None), "code", "")
        sms_wallet_enabled = bool(subscription and subscription.status in {"trial", "active"} and plan_code in {"test-30", "annual-panel"})
        ends_at = subscription.ends_at if subscription else None
        days_left = max((timezone.localdate(ends_at) - today).days, 0) if ends_at else None
        checks = Check.all_objects.filter(organization_id=organization.pk, status__in=["received", "issued", "spent"])
        check_summary = checks.aggregate(count=Count("id"), amount=Sum("amount"))
        finance.update({
            "sms_wallet_enabled": sms_wallet_enabled,
            "sms_credit_toman": scalar(organization.sms_credit_balance_toman if sms_wallet_enabled else 0),
            "sms_plan_quota": int(getattr(getattr(subscription, "plan", None), "sms_quota", 0) or 0) if sms_wallet_enabled else 0,
            "panel_expires_at": scalar(ends_at),
            "panel_days_left": days_left,
            "checks_in_way_count": int(check_summary["count"] or 0),
            "checks_in_way_amount_toman": scalar(check_summary["amount"] or 0),
        })
    return response({
        "date": today.isoformat(),
        "repair_buckets": buckets,
        "permissions": {"repairs": can_view_repairs, "finance": can_view_finance},
        "finance": finance,
    })


@api_view(["GET"])
def repair_bucket(request):
    organization, _capabilities = _workshop_access(request)
    bucket = str(request.GET.get("bucket") or "").strip()
    if bucket not in REPAIR_BUCKETS:
        raise ApiError("repair_bucket_invalid", "بخش پرونده‌های درخواستی معتبر نیست.", 400)
    _label, statuses = REPAIR_BUCKETS[bucket]
    queryset = Repair.all_objects.filter(
        organization_id=organization.pk,
        status__in=statuses,
    ).select_related("device", "device__customer").order_by("-updated_at", "-id")
    query = str(request.GET.get("q") or "").strip()[:100]
    if query:
        queryset = queryset.filter(
            Q(code__icontains=query)
            | Q(device__brand__icontains=query)
            | Q(device__marketing_name__icontains=query)
            | Q(device__model__icontains=query)
            | Q(device__customer__name__icontains=query)
            | Q(device__customer__phone__icontains=query)
        )

    def serialize(item):
        customer = item.device.customer
        return {
            "id": item.pk,
            "receipt_code": item.code or "",
            "status": item.status,
            "status_label": item.get_status_display(),
            "device": {
                "brand": item.device.brand or "",
                "model": item.device.marketing_name or item.device.model or "",
            },
            "customer": {"name": customer.name or "", "phone": customer.phone or ""},
            "problem": (item.problem or "")[:300],
            "created_at": scalar(item.created_at),
            "updated_at": scalar(item.updated_at),
        }

    items, meta = page_number(request, queryset, serialize, default_size=25, max_size=100)
    meta.update({"bucket": bucket, "label": REPAIR_BUCKETS[bucket][0], "workspace_id": organization.pk})
    return response(items, meta=meta)


RECEPTION_STATUSES = {
    "received", "waiting_coordination", "waiting_part", "checking", "repairing",
    "outsourced", "done", "returned", "delivered",
}

RECEPTION_BUCKETS = {
    "working": ("در حال اقدام", ["received", "checking", "repairing", "outsourced"]),
    "ready": ("آماده تحویل", ["done"]),
    "waiting_part": ("منتظر قطعه", ["waiting_part"]),
    "waiting_coordination": ("منتظر هماهنگی", ["waiting_coordination"]),
    "archive": ("بایگانی", ["delivered", "returned"]),
}


def _serialize_reception(item, *, detail=False):
    customer = item.device.customer
    device = item.device
    result = {
        "id": item.pk,
        "receipt_code": item.code or "",
        "status": item.status,
        "status_label": item.get_status_display(),
        "repair_result": item.repair_result,
        "repair_result_label": item.get_repair_result_display(),
        "device": {
            "type": device.device_type or "",
            "brand": device.brand or "",
            "model": device.marketing_name or device.model or "",
        },
        "customer": {"name": customer.name or "", "phone": customer.phone or ""},
        "problem": (item.problem or "")[:2000],
        "created_at": scalar(item.created_at),
        "updated_at": scalar(item.updated_at),
        "delivered_at": scalar(item.delivered_at),
    }
    if detail:
        result.update({
            "estimated_customer_cost_toman": scalar(item.estimated_customer_cost),
            "intake_batch_id": str(item.intake_batch_id) if item.intake_batch_id else None,
            # IMEI, serial number, device credentials, and financial transactions
            # are intentionally not part of the mobile reception response.
        })
    return result


@api_view(["GET"])
def receptions(request):
    """Paginated, read-only reception register for the active workshop."""
    organization, _capabilities = _workshop_access(request)
    queryset = (
        Repair.all_objects.filter(organization_id=organization.pk)
        .select_related("device", "device__customer")
        .order_by("-created_at", "-id")
    )
    bucket_filter = str(request.GET.get("bucket") or "").strip()
    if bucket_filter:
        if bucket_filter not in RECEPTION_BUCKETS:
            raise ApiError("reception_bucket_invalid", "بخش پذیرش معتبر نیست.", 400)
        _label, bucket_statuses = RECEPTION_BUCKETS[bucket_filter]
        queryset = queryset.filter(status__in=bucket_statuses)

    status_filter = str(request.GET.get("status") or "all").strip()
    if status_filter != "all":
        if status_filter not in RECEPTION_STATUSES:
            raise ApiError("reception_status_invalid", "وضعیت پذیرش معتبر نیست.", 400)
        if bucket_filter and status_filter not in RECEPTION_BUCKETS[bucket_filter][1]:
            raise ApiError("reception_filter_conflict", "وضعیت انتخاب‌شده با بخش پذیرش هم‌خوانی ندارد.", 400)
        queryset = queryset.filter(status=status_filter)
    query = str(request.GET.get("q") or "").strip()[:100]
    if query:
        from repairs.view_support import normalize_digits, only_digits

        normalized = normalize_digits(query)
        digits_only = only_digits(normalized)
        terms = (
            Q(code__icontains=query)
            | Q(device__brand__icontains=query)
            | Q(device__marketing_name__icontains=query)
            | Q(device__model__icontains=query)
            | Q(device__customer__name__icontains=query)
            | Q(problem__icontains=query)
        )
        if digits_only:
            terms |= Q(code__icontains=digits_only) | Q(device__customer__phone__icontains=digits_only)
        queryset = queryset.filter(terms)
    items, meta = page_number(request, queryset, _serialize_reception, default_size=25, max_size=100)
    meta.update({
        "status": status_filter,
        "bucket": bucket_filter or None,
        "bucket_label": RECEPTION_BUCKETS[bucket_filter][0] if bucket_filter else None,
        "workspace_id": organization.pk,
    })
    return response(items, meta=meta)


@api_view(["GET"])
def reception_detail(request, repair_id):
    """Read a single reception only inside the active workshop."""
    organization, _capabilities = _workshop_access(request)
    item = (
        Repair.all_objects.filter(pk=repair_id, organization_id=organization.pk)
        .select_related("device", "device__customer")
        .first()
    )
    if not item:
        raise ApiError("reception_not_found", "پروندهٔ پذیرش پیدا نشد.", 404)
    return response(_serialize_reception(item, detail=True))


def _masked_imei(value):
    digits = "".join(character for character in str(value or "") if character.isdigit())
    return f"{digits[:4]}•••••••{digits[-4:]}" if len(digits) == 15 else ""


@api_view(["GET"])
def theft_center(request):
    """Return only this operator's sightings and reports matching their account phone."""
    organization, _capabilities = _workshop_access(request)
    sightings = ImeiTheftSighting.objects.filter(
        operator_user_id=request.user.pk,
    ).select_related("report").order_by("-created_at")[:50]
    sighting_items = [{
        "id": item.pk,
        "imei": _masked_imei(item.imei),
        "status": item.status,
        "status_label": item.get_status_display(),
        "repair_code": item.repair_code,
        "created_at": scalar(item.created_at),
        "review_note": item.review_note,
        "can_manage": item.status in {"open", "reviewed"},
    } for item in sightings]
    profile = AccountProfile.objects.filter(user_id=request.user.pk).only("phone").first()
    phone = normalize_phone(getattr(profile, "phone", ""))
    reports = ImeiReport.objects.none()
    if phone:
        reports = ImeiReport.objects.filter(
            report_type=ImeiReport.THEFT,
            reporter_phone=phone,
        ).annotate(sightings_total=Count("sightings")).order_by("-created_at")[:50]
    report_items = [{
        "tracking_code": item.tracking_code,
        "imei": _masked_imei(item.imei),
        "device": item.device_label,
        "status": item.approval_status,
        "active": item.has_valid_alert,
        "valid_until": scalar(item.valid_until),
        "created_at": scalar(item.created_at),
        "sightings_count": item.sightings_total,
    } for item in reports]
    return response({
        "sightings": sighting_items,
        "my_reports": report_items,
        "workspace_id": organization.pk,
    })


@api_view(["POST"])
def review_theft_sighting(request, sighting_id):
    _organization, _capabilities = _workshop_access(request)
    item = ImeiTheftSighting.objects.filter(pk=sighting_id, operator_user_id=request.user.pk).first()
    if not item:
        raise ApiError("sighting_not_found", "گزارش مشاهده پیدا نشد.", 404)
    data = request_data(request)
    new_status = str(data.get("status") or "reviewed").strip()
    allowed_next = {"open": {"reviewed", "closed"}, "reviewed": {"closed"}, "closed": set()}
    if new_status not in allowed_next.get(item.status, set()):
        raise ApiError("sighting_transition_invalid", "تغییر وضعیت این گزارش مجاز نیست.", 409)
    item.status = new_status
    if new_status in {"reviewed", "closed"} and not item.reviewed_at:
        item.reviewed_at = timezone.now()
    note = str(data.get("review_note") or "").strip()
    if note:
        item.review_note = note[:1000]
    item.save(update_fields=["status", "reviewed_at", "review_note"])
    return response({"id": item.pk, "status": item.status, "status_label": item.get_status_display(), "reviewed_at": scalar(item.reviewed_at)})


@api_view(["POST"])
def notification_read(request, notification_id):
    organization, _capabilities = _workshop_access(request)
    from repairs.models import RepairNotification

    item = RepairNotification.all_objects.filter(pk=notification_id, organization_id=organization.pk).first()
    if not item:
        raise ApiError("notification_not_found", "اعلان پیدا نشد.", 404)
    if not item.is_read:
        item.is_read = True
        item.save(update_fields=["is_read"])
    return response({"id": item.pk, "is_read": item.is_read})
