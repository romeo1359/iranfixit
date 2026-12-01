"""Parts catalogue, sourcing market, chat, and repair part views.

Generated from the former monolithic ``repairs.views`` module.
"""

import hashlib
import json
import secrets
from concurrent.futures import ThreadPoolExecutor

from django.core.cache import cache
from django.core import signing
from django.core.paginator import Paginator
from django.db import close_old_connections
from django.http import HttpResponse, JsonResponse
from django.template.loader import render_to_string
from django.urls import reverse
from urllib.parse import quote

from .view_support import *
from .person_location import canonical_person_location, sync_person_location

PART_OFFER_VALIDITY_HOURS = (1, 3, 6, 12, 24, 48, 72)
SUPPLIER_PART_REQUEST_VALIDITY_HOURS = 48
_SUPPLIER_MARKET_REFRESH_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="supplier-market-refresh")
_SUPPLIER_DASHBOARD_REFRESH_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="supplier-dashboard-refresh")
LEGACY_MARKET_TRADE_ACTIONS = {
    "offer_payment_report", "offer_payment_confirm", "seller_offer_dispatch",
    "return_supplier_decision", "request_fulfilled", "return_workshop_complete",
    "offer_delivered", "offer_returned",
}


def _supplier_part_request_is_archived(part_request, *, now=None):
    """A request is available for new supplier offers for exactly 48 hours."""
    created_at = getattr(part_request, "created_at", None)
    if not created_at:
        return True
    return created_at < (now or timezone.now()) - timedelta(hours=SUPPLIER_PART_REQUEST_VALIDITY_HOURS)

def platform_part_catalog_context():
    qs = PlatformCatalogItem.objects.filter(is_active=True)
    return {
        "platform_part_categories": list(qs.filter(item_type="part_category").order_by("sort_order", "name")),
        "platform_part_items": list(qs.filter(item_type="part_item").order_by("category", "sort_order", "name")),
        "platform_device_brands": list(qs.filter(item_type="device_brand").order_by("sort_order", "name")),
        "platform_device_models": list(qs.filter(item_type="device_model").order_by("parent_name", "sort_order", "name")),
        "platform_part_colors": list(qs.filter(item_type="device_color").order_by("sort_order", "name")),
        "platform_part_qualities": list(qs.filter(item_type="part_quality").order_by("sort_order", "name")),
    }

def make_part_batch_code():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "PB" + "".join(secrets.choice(alphabet) for _ in range(10))

def _parts_market_or_catalog_redirect(request):
    if panel_capabilities_for_user(request.user).get("parts_market"):
        return redirect("repairs:parts_market")
    messages.warning(request, "برای مشاهده و مدیریت پیشنهادهای قطعه باید ماژول «قطعات آنلاین» در پنل شما فعال باشد.")
    return redirect("saas:module_catalog")

def _catalog_values(value):
    return {
        compact_search_value(item)
        for item in (value or "").replace("،", ",").split(",")
        if compact_search_value(item)
    }

def _master_part_is_compatible(master_item, repair):
    repair_brand = compact_search_value(repair.device.brand or "")
    repair_models = {
        compact_search_value(repair.device.model or ""),
        compact_search_value(repair.device.marketing_name or ""),
    } - {""}
    allowed_brands = _catalog_values(master_item.compatible_brands)
    if master_item.parent_name:
        allowed_brands.add(compact_search_value(master_item.parent_name))
    allowed_models = _catalog_values(master_item.compatible_models)
    if allowed_brands and repair_brand and repair_brand not in allowed_brands:
        return False
    if allowed_models and repair_models and not (allowed_models & repair_models):
        return False
    return True

@login_required(login_url="/login/")
def repair_parts_invoice(request, repair_id):
    repair = get_object_or_404(Repair, pk=repair_id)
    messages.info(request, "فرایند فاکتور قطعه حذف شده است؛ درخواست هر قطعه را از صفحهٔ منتظر قطعه مدیریت کنید.")
    return redirect("repairs:waiting_part", repair_id=repair.pk)

    # Kept temporarily for source-history compatibility. The legacy endpoint
    # above intentionally prevents any further batch-invoice writes.
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"),
        pk=repair_id,
    )
    if request.method == "POST":
        batch_title = normalize_digits(request.POST.get("batch_title", "")).strip() or f"فاکتور قطعه قبض {repair.code}"
        master_item_ids = request.POST.getlist("master_item_id")
        quantities = request.POST.getlist("quantity")
        qualities = request.POST.getlist("quality")
        colors = request.POST.getlist("color")
        budgets = request.POST.getlist("max_budget")
        notes = request.POST.getlist("note")
        urgency = request.POST.get("urgency", "normal")
        if urgency not in dict(PartRequest.URGENCY):
            urgency = "normal"
        batch_code = make_part_batch_code()
        selected_ids = [only_digits(value) for value in master_item_ids if only_digits(value)]
        master_items = {
            str(row.pk): row
            for row in PlatformCatalogItem.objects.filter(
                pk__in=selected_ids,
                item_type="part_item",
                is_active=True,
            )
        }
        created = 0
        invalid_rows = []
        with transaction.atomic():
            for idx, raw_id in enumerate(master_item_ids):
                item_id = only_digits(raw_id)
                if not item_id:
                    continue
                master_item = master_items.get(item_id)
                if not master_item:
                    invalid_rows.append(idx + 1)
                    continue
                if not _master_part_is_compatible(master_item, repair):
                    invalid_rows.append(idx + 1)
                    continue
                quality = qualities[idx] if idx < len(qualities) and qualities[idx] in dict(PartRequest.QUALITY) else "any"
                PartRequest.objects.create(
                    repair=repair,
                    created_by=request.user,
                    master_item=master_item,
                    part_name=master_item.name,
                    part_category=master_item.category or "",
                    quantity=positive_int(quantities[idx] if idx < len(quantities) else ""),
                    device_brand=repair.device.brand,
                    device_model=repair.device.marketing_name or repair.device.model,
                    color=normalize_digits(colors[idx] if idx < len(colors) else "").strip(),
                    quality=quality,
                    urgency=urgency,
                    max_budget=positive_money(budgets[idx] if idx < len(budgets) else ""),
                    note=normalize_digits(notes[idx] if idx < len(notes) else "").strip(),
                    batch_code=batch_code,
                    batch_title=batch_title,
                    status="open",
                )
                created += 1
            if invalid_rows:
                transaction.set_rollback(True)
        if invalid_rows:
            messages.error(request, "ردیف‌های نامعتبر یا ناسازگار با برند و مدل پذیرش: " + "، ".join(str(number) for number in invalid_rows))
            return redirect("repairs:waiting_part", repair_id=repair.id)
        if not created:
            messages.error(request, "حداقل یک قطعه را از فهرست واحد قطعات انتخاب کنید.")
            return redirect("repairs:waiting_part", repair_id=repair.id)
        repair.status = "waiting_part"
        repair.repair_result = "pending"
        repair.result_note = "\n".join(x for x in [repair.result_note, f"فاکتور قطعه {batch_code}: {batch_title}"] if x)
        repair.save(update_fields=["status", "repair_result", "result_note"])
        log_repair_notification(
            repair,
            "waiting_part_supplier",
            "پنل فروشندگان قطعه",
            f"فاکتور قطعه {batch_code} برای قبض {repair.code} با {created} قلم قطعه منتشر شد.",
        )
        messages.success(request, f"فاکتور قطعه با {created} قلم منتشر شد و در پنل تأمین‌کنندگان نمایش داده می‌شود.")
        return _parts_market_or_catalog_redirect(request)
    recent_batches = []
    seen = set()
    for item in repair.part_requests.exclude(batch_code="").order_by("-created_at")[:40]:
        if item.batch_code in seen:
            continue
        seen.add(item.batch_code)
        batch_items = list(repair.part_requests.filter(batch_code=item.batch_code).select_related("master_item").prefetch_related("offers", "offers__seller"))
        recent_batches.append({
            "code": item.batch_code,
            "title": item.batch_title or item.batch_code,
            "count": len(batch_items),
            "items": [_decorate_part_request_for_market(x) for x in batch_items],
            "created_at": item.created_at,
        })
    return render(
        request,
        "repairs/parts_invoice.html",
        repair_summary_context(
            request,
            repair,
            quality_choices=PartRequest.QUALITY,
            urgency_choices=PartRequest.URGENCY,
            recent_batches=recent_batches,
            **platform_part_catalog_context(),
        ),
    )

def repair_waiting_part(request, repair_id):
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"),
        pk=repair_id,
    )
    if request.method == "POST":
        master_item_id = only_digits(request.POST.get("master_item_id"))
        master_item = PlatformCatalogItem.objects.filter(pk=master_item_id, item_type="part_item", is_active=True).first() if master_item_id else None
        part_type = master_item.name if master_item else normalize_digits(request.POST.get("part_type", "")).strip()
        supplier_note = normalize_digits(request.POST.get("supplier_note", "")).strip()
        notify_customer = status_sms_requested(request)
        publish_to_sellers = request.POST.get("notify_suppliers") == "on"
        quantity = positive_int(request.POST.get("quantity"))
        quality = request.POST.get("quality", "any")
        if quality not in dict(PartRequest.QUALITY):
            quality = "any"
        urgency = request.POST.get("urgency", "normal")
        if urgency not in dict(PartRequest.URGENCY):
            urgency = "normal"
        color = normalize_digits(request.POST.get("color", "")).strip()
        requested_device_brand = normalize_digits(request.POST.get("device_brand", "")).strip()
        requested_device_model = normalize_digits(request.POST.get("device_model", "")).strip()
        device_catalog_id = only_digits(request.POST.get("device_catalog_id"))
        if device_catalog_id:
            catalog_device = TacDeviceIdentity.objects.exclude(source="pending_review").filter(pk=device_catalog_id).first()
            if catalog_device:
                requested_device_brand = catalog_device.brand
                requested_device_model = catalog_device.marketing_name or catalog_device.technical_model
        requested_part_category = master_item.category if master_item else normalize_digits(request.POST.get("part_category", "")).strip()
        max_budget = positive_money(request.POST.get("max_budget"))
        repair_brand = (repair.device.brand or "").strip()
        repair_model = (repair.device.marketing_name or repair.device.model or "").strip()
        if not master_item:
            messages.error(request, "نام قطعه را از فهرست واحد قطعات مرکز کنترل انتخاب کنید.")
            return redirect("repairs:waiting_part", repair_id=repair.id)
        allowed_models = {value.strip() for value in (master_item.compatible_models or "").replace("،", ",").split(",") if value.strip()}
        if master_item.parent_name and repair_brand and master_item.parent_name.casefold() != repair_brand.casefold():
            messages.error(request, "قطعه انتخاب‌شده با برند دستگاه این پذیرش سازگار نیست.")
            return redirect("repairs:waiting_part", repair_id=repair.id)
        if allowed_models and repair_model and repair_model not in allowed_models and (repair.device.model or "").strip() not in allowed_models:
            messages.error(request, "قطعه انتخاب‌شده برای مدل دستگاه این پذیرش تعریف نشده است.")
            return redirect("repairs:waiting_part", repair_id=repair.id)

        repair.status = "waiting_part"
        repair.repair_result = "pending"
        repair.result_note = f"منتظر قطعه: {part_type}"
        if supplier_note:
            repair.result_note += f" - {supplier_note}"
        repair.save(update_fields=["status", "repair_result", "result_note"])

        if notify_customer:
            message = f"مشتری گرامی، دستگاه شما با قبض {repair.code} منتظر تامین قطعه {part_type} است."
            log_repair_notification(repair, "waiting_part_customer", repair.device.customer.phone, message)

        if publish_to_sellers:
            part_request = (
                PartRequest.objects.filter(
                    repair=repair,
                    part_name=part_type,
                    status__in=["open", "quoted"],
                )
                .order_by("-created_at")
                .first()
            )
            if not part_request:
                part_request = PartRequest(repair=repair, part_name=part_type, created_by=request.user)
            part_request.master_item = master_item
            part_request.part_category = requested_part_category
            part_request.part_name = master_item.name
            part_request.quantity = quantity
            part_request.device_brand = repair_brand
            part_request.device_model = repair_model
            part_request.color = color
            part_request.quality = quality
            part_request.urgency = urgency
            part_request.max_budget = max_budget
            part_request.note = supplier_note
            part_request.status = "quoted" if part_request.pk and part_request.offers.exists() else "open"
            part_request.save()
            message = f"درخواست تامین قطعه برای قبض {repair.code}: {part_type} - {repair.device.brand} {repair.device.marketing_name or repair.device.model}"
            log_repair_notification(repair, "waiting_part_supplier", "پنل فروشندگان قطعه", message)
            messages.success(request, "درخواست قطعه در پنل فروشندگان منتشر شد.")
        else:
            messages.success(request, "وضعیت تعمیر به «منتظر قطعه» تغییر کرد.")
        if publish_to_sellers:
            return _parts_market_or_catalog_redirect(request)
        return redirect("repairs:list")

    existing_requests = [
        _decorate_part_request_for_market(item)
        for item in repair.part_requests.prefetch_related("offers", "offers__seller").order_by("-created_at")
    ]
    return render(
        request,
        "repairs/waiting_part.html",
        repair_summary_context(
            request,
            repair,
            existing_part_requests=existing_requests,
            quality_choices=PartRequest.QUALITY,
            urgency_choices=PartRequest.URGENCY,
            **platform_part_catalog_context(),
            sellers=part_sellers_for_workshop(getattr(request, "organization", None) or getattr(repair, "organization", None)),
        ),
    )

def _seller_profile_for_user(user):
    seller = PartSeller.objects.filter(user=user, is_active=True).first()
    if seller:
        return seller
    profile = AccountProfile.objects.filter(user=user, public_role="supplier", status="active").first()
    supplier_org = business_organization_for_user(
        user,
        Organization.TYPE_SUPPLIER,
        create_if_missing=bool(profile),
    )
    if not profile and not supplier_org:
        return None
    base_name = (
        getattr(profile, "organization_name", "")
        or getattr(supplier_org, "name", "")
        or getattr(profile, "full_name", "")
        or user.get_full_name()
        or user.username
    ).strip()
    name = base_name or f"supplier-{user.id}"
    if PartSeller.objects.filter(organization=supplier_org, name=name).exclude(user=user).exists():
        suffix = 2
        candidate = f"{name} ({suffix})"
        while PartSeller.objects.filter(organization=supplier_org, name=candidate).exclude(user=user).exists():
            suffix += 1
            candidate = f"{name} ({suffix})"
        name = candidate
    seller, _created = PartSeller.objects.update_or_create(
        user=user,
        defaults={
            "name": name,
            "organization": supplier_org,
            "phone": getattr(profile, "phone", "") or getattr(supplier_org, "phone", "") or user.username,
            "email": getattr(user, "email", "") or getattr(supplier_org, "email", ""),
            "province": getattr(profile, "province", "") or getattr(supplier_org, "province", ""),
            "city": getattr(profile, "city", "") or getattr(supplier_org, "city", ""),
            "address": getattr(profile, "address", "") or getattr(supplier_org, "address", ""),
            "latitude": getattr(profile, "latitude", None) or getattr(supplier_org, "latitude", None),
            "longitude": getattr(profile, "longitude", None) or getattr(supplier_org, "longitude", None),
            "is_active": True,
        },
    )
    return seller

def _save_supplier_location_from_request(request, *, seller, supplier_org, seller_user):
    location = canonical_person_location(
        province=normalize_digits(request.POST.get("province", "")).strip(),
        city=normalize_digits(request.POST.get("city", "")).strip(),
        address=normalize_digits(request.POST.get("address", "")).strip(),
        latitude=request.POST.get("latitude"),
        longitude=request.POST.get("longitude"),
    )
    for field, value in location.items():
        setattr(seller, field, value)
    if supplier_org:
        sync_person_location(seller.phone, location, organization_id=supplier_org.pk)
        from saas.models import AccountProfile, Organization as SaasOrganization
        with public_schema_context():
            AccountProfile.objects.filter(user=seller_user).update(**location)
            SaasOrganization.objects.filter(pk=supplier_org.pk).update(**location)
    return location


@login_required(login_url="/login/")
def supplier_store_profile(request):
    caps = panel_capabilities_for_user(request.user)
    if caps.get("role") != "seller" and not request.user.is_superuser:
        return HttpResponseForbidden("این صفحه فقط برای پنل تأمین‌کننده است.")
    support_supplier_org = getattr(request, "organization", None) if request.user.is_superuser and getattr(getattr(request, "organization", None), "organization_type", "") == Organization.TYPE_SUPPLIER else None
    if request.user.is_superuser and support_supplier_org is None and caps.get("role") != "seller":
        return HttpResponseForbidden("برای ویرایش پروفایل فروشگاه، ابتدا از سوپرادمین وارد پنل همان تأمین‌کننده شوید.")
    seller_user = support_supplier_org.owner if support_supplier_org and support_supplier_org.owner_id else request.user
    seller = _seller_profile_for_user(seller_user)
    supplier_org = _supplier_organization_for_seller(seller)
    if not seller:
        return HttpResponseForbidden("حساب تأمین‌کننده فعال یا متصل به پروفایل فروشگاه نیست.")
    if request.method == "POST":
        new_name = normalize_digits(request.POST.get("name", "")).strip() or seller.name
        if PartSeller.objects.filter(organization=supplier_org, name=new_name).exclude(pk=seller.pk).exists():
            messages.error(request, "این نام فروشگاه قبلاً برای تأمین‌کننده دیگری ثبت شده است.")
            return redirect("repairs:supplier_store_profile")
        seller.organization = supplier_org
        seller.name = new_name
        seller.phone = normalize_phone(request.POST.get("phone", "")) or seller.phone
        seller.email = normalize_digits(request.POST.get("email", "")).strip()
        try:
            _save_supplier_location_from_request(request, seller=seller, supplier_org=supplier_org, seller_user=seller_user)
        except ValidationError as exc:
            messages.error(request, "؛ ".join(exc.messages))
            return redirect("repairs:supplier_store_profile")
        seller.working_hours = normalize_digits(request.POST.get("working_hours", "")).strip()
        seller.store_description = normalize_digits(request.POST.get("store_description", "")).strip()
        seller.note = normalize_digits(request.POST.get("note", "")).strip()
        seller.is_open_for_visits = request.POST.get("is_open_for_visits") == "on"
        seller.save(update_fields=[
            "name", "phone", "email", "province", "city", "address", "latitude", "longitude", "working_hours",
            "organization", "store_description", "note", "is_open_for_visits", "updated_at",
        ])
        messages.success(request, "پروفایل فروشگاه با موفقیت ذخیره شد.")
        return redirect("repairs:supplier_store_profile")
    profile_score = sum(bool(getattr(seller, field, "")) for field in ["name", "phone", "province", "city", "address", "working_hours", "store_description"])
    iran_provinces, iran_city_map = province_city_choices()
    return render(request, "repairs/supplier_store_profile.html", {
        "seller": seller,
        "supplier_org": supplier_org,
        "profile_percent": int((profile_score / 7) * 100),
        "iran_provinces": iran_provinces,
        "iran_city_map": iran_city_map,
    })


def _supplier_role_context(request):
    caps = panel_capabilities_for_user(request.user)
    support_org = getattr(request, "organization", None) if request.user.is_superuser and getattr(getattr(request, "organization", None), "organization_type", "") == Organization.TYPE_SUPPLIER else None
    if caps.get("role") != "seller" and not support_org:
        return None, None, None
    seller_user = support_org.owner if support_org and support_org.owner_id else request.user
    seller = _seller_profile_for_user(seller_user)
    if not seller:
        return None, None, None
    return seller, seller_user, _supplier_organization_for_seller(seller)


def _refresh_supplier_dashboard_metrics(user_id, cache_key, lock_key):
    """Refresh cross-tenant supplier counters off the request path."""
    close_old_connections()
    metrics = {"total": 0, "pending": 0, "accepted": 0, "today": 0}
    try:
        from django.db.models import Count

        today_start = timezone.localtime(timezone.now()).replace(hour=0, minute=0, second=0, microsecond=0)
        with public_schema_context():
            organizations = list(Organization.objects.filter(
                organization_type=Organization.TYPE_WORKSHOP,
                status__in=["active", "trial"],
            ).only("id", "schema_name"))
            with connection.cursor() as cursor:
                cursor.execute("select table_schema from information_schema.tables where table_name = %s", ["repairs_partoffer"])
                existing_offer_schemas = {row[0] for row in cursor.fetchall()}
        schemas = sorted({org.schema_name for org in organizations if org.schema_name in existing_offer_schemas})
        for schema in schemas:
            try:
                close_old_connections()
                with tenant_schema_context(schema):
                    rows = PartOffer.all_objects.filter(seller__user_id=user_id).values("status").annotate(total=Count("pk"))
                    for row in rows:
                        metrics["total"] += row["total"]
                        if row["status"] == "pending":
                            metrics["pending"] += row["total"]
                        elif row["status"] == "accepted":
                            metrics["accepted"] += row["total"]
                    metrics["today"] += PartOffer.all_objects.filter(
                        seller__user_id=user_id, created_at__gte=today_start
                    ).count()
            except Exception:
                logger.exception("supplier dashboard metric query failed", extra={"schema": schema})
            finally:
                close_old_connections()
        cache.set(cache_key, metrics, 300)
    except Exception:
        logger.exception("supplier dashboard metrics refresh failed", extra={"user_id": user_id})
    finally:
        try:
            cache.delete(lock_key)
        except Exception:
            pass
        close_old_connections()


@login_required(login_url="/login/")
@require_http_methods(["GET"])
def supplier_dashboard(request):
    seller, seller_user, supplier_org = _supplier_role_context(request)
    if not seller:
        return HttpResponseForbidden("این صفحه فقط برای پنل تأمین‌کننده است.")
    cache_key = f"supplier-dashboard:offers:v1:{seller_user.pk}"
    try:
        metrics = cache.get(cache_key)
    except Exception:
        metrics = None
    metrics_loading = False
    if metrics is None:
        metrics = {"total": 0, "pending": 0, "accepted": 0, "today": 0}
        metrics_loading = True
        lock_key = f"{cache_key}:refresh-lock"
        try:
            if cache.add(lock_key, "1", timeout=300):
                _SUPPLIER_DASHBOARD_REFRESH_POOL.submit(_refresh_supplier_dashboard_metrics, seller_user.pk, cache_key, lock_key)
        except Exception:
            metrics_loading = True
    return render(request, "repairs/supplier_dashboard.html", {
        "seller": seller,
        "supplier_org": supplier_org,
        "metrics": metrics,
        "metrics_loading": metrics_loading,
        "open_saas_invoices": _open_saas_invoices_for_user(seller_user),
    })


@login_required(login_url="/login/")
@require_http_methods(["GET", "POST"])
def supplier_settings(request):
    seller, seller_user, supplier_org = _supplier_role_context(request)
    if not seller:
        return HttpResponseForbidden("این صفحه فقط برای پنل تأمین‌کننده است.")
    if request.method == "POST":
        if not (request.user.is_superuser or supplier_org and supplier_org.owner_id == seller_user.pk):
            return HttpResponseForbidden("فقط مالک تأمین‌کننده مجاز به تغییر قوانین ضمانت است.")
        raw_days = only_digits(request.POST.get("default_warranty_days", ""))
        try:
            days = int(raw_days or 0)
        except (TypeError, ValueError):
            days = -1
        terms = normalize_digits(request.POST.get("warranty_terms", "")).strip()
        if days < 0 or days > 3650 or len(terms) > 10000:
            messages.error(request, "مدت ضمانت باید بین صفر تا ۳۶۵۰ روز و متن قوانین حداکثر ۱۰٬۰۰۰ نویسه باشد.")
            return redirect("repairs:supplier_settings")
        seller.default_warranty_days = days
        seller.warranty_terms = terms
        seller.save(update_fields=["default_warranty_days", "warranty_terms", "updated_at"])
        try:
            cache.set(f"parts-market:supplier-version:{seller_user.pk}", secrets.token_urlsafe(12), timeout=86400)
            cache.delete(f"supplier-dashboard:offers:v1:{seller_user.pk}")
        except Exception:
            pass
        messages.success(request, "قوانین ضمانت قطعات ذخیره شد و در پیشنهادهای جدید درج می‌شود.")
        return redirect("repairs:supplier_settings")
    return render(request, "repairs/supplier_settings.html", {
        "seller": seller,
        "supplier_org": supplier_org,
    })

def _open_saas_invoices_for_user(user, limit=8):
    return (
        SaasPurchaseInvoice.objects
        .select_related("organization", "module", "plan", "purchased_by")
        .filter(status="pending_payment")
        .filter(Q(purchased_by=user) | Q(organization__owner=user) | Q(organization__memberships__user=user))
        .distinct()
        .order_by("-created_at")[:limit]
    )

def _part_request_queryset(*, cross_organization=False):
    manager = PartRequest.all_objects if cross_organization else PartRequest.objects
    return (
        manager.select_related(
            "organization", "repair", "repair__device", "repair__device__customer", "selected_offer", "selected_offer__seller"
        )
        .prefetch_related(
            Prefetch("offers", queryset=PartOffer.all_objects.select_related("seller"))
        )
        .order_by("-created_at")
    )

def _trusted_market_request_context(source_schema, organization_id):
    """Resolve a supplier-supplied schema through the shared Organization registry."""
    from saas.services import operational_schema_for_organization
    with public_schema_context():
        organization = Organization.objects.filter(
            pk=organization_id, organization_type=Organization.TYPE_WORKSHOP,
            status__in=["active", "trial"],
        ).first()
        if not organization:
            return None, ""
        trusted_schema = operational_schema_for_organization(organization)
        if not trusted_schema or trusted_schema != source_schema:
            return None, ""
        return organization, trusted_schema


def _supplier_market_cache_key(seller, seller_location, *, query="", category="", supplier_can_use_courier=False, archived=False):
    user_id = getattr(seller, "user_id", None)
    supplier_id = getattr(seller, "pk", None)
    try:
        version = cache.get(f"parts-market:supplier-version:{user_id}", "0")
    except Exception:
        version = "0"
    try:
        source_version = cache.get("parts-market:source-version", "0")
    except Exception:
        source_version = "0"
    dimensions = json.dumps(
        [user_id, supplier_id, seller_location or {}, query or "", category or "", bool(supplier_can_use_courier), bool(archived), str(version), str(source_version)],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(dimensions.encode("utf-8")).hexdigest()
    return f"parts-market:supplier-rows:v1:{digest}"


def _supplier_variant_key(part_request):
    return tuple(compact_search_value(value) for value in (
        getattr(part_request, "part_name", ""),
        getattr(part_request, "part_category", ""),
        getattr(part_request, "device_brand", ""),
        getattr(part_request, "device_model", ""),
        getattr(part_request, "color", ""),
        getattr(part_request, "quality", ""),
    ))


def _supplier_market_requests(seller, seller_location, *, query="", category="", supplier_can_use_courier=False, archived=False):
    """Cache the rendered view per supplier; source requests are shared separately."""
    key = _supplier_market_cache_key(seller, seller_location, query=query, category=category, supplier_can_use_courier=supplier_can_use_courier, archived=archived)
    try:
        cached_rows = cache.get(key)
    except Exception:
        cached_rows = None
    if cached_rows is not None:
        return cached_rows
    rows = _build_supplier_market_requests(seller, seller_location, query=query, category=category, supplier_can_use_courier=supplier_can_use_courier, archived=archived)
    try:
        cache.set(key, rows, timeout=30)
    except Exception:
        pass
    return rows


def _build_supplier_market_requests(seller, seller_location, *, query="", category="", supplier_can_use_courier=False, archived=False):
    """Decorate shared anonymous requests for this supplier without exposing other offers."""
    try:
        source_version = cache.get("parts-market:source-version", "0")
    except Exception:
        source_version = "0"
    source_key_data = json.dumps(
        [query or "", category or "", bool(archived), str(source_version)], ensure_ascii=False, separators=(",", ":")
    )
    source_key = "parts-market:source-rows:v3:" + hashlib.sha256(source_key_data.encode("utf-8")).hexdigest()
    stale_key_data = json.dumps([query or "", category or "", bool(archived)], ensure_ascii=False, separators=(",", ":"))
    stale_key = "parts-market:source-rows:last-good:v3:" + hashlib.sha256(stale_key_data.encode("utf-8")).hexdigest()
    try:
        source_rows = cache.get(source_key)
    except Exception:
        source_rows = None
    if source_rows is None:
        try:
            source_rows = cache.get(stale_key)
        except Exception:
            source_rows = None
        if source_rows is not None:
            # Keep supplier entry responsive on cache expiry or an update. Serve the
            # last safe snapshot while one bounded background refresh updates Redis.
            lock_key = f"{source_key}:refresh-lock"
            try:
                should_refresh = cache.add(lock_key, "1", timeout=180)
            except Exception:
                should_refresh = False
            if should_refresh:
                _SUPPLIER_MARKET_REFRESH_POOL.submit(
                    _refresh_supplier_market_source_rows,
                    query=query, category=category, archived=archived,
                    source_key=source_key, stale_key=stale_key, lock_key=lock_key,
                )
        else:
            source_rows = _load_supplier_market_source_rows(query=query, category=category, archived=archived)
            try:
                cache.set(source_key, source_rows, timeout=60)
                cache.set(stale_key, source_rows, timeout=3600)
            except Exception:
                pass

    rows = []
    market_now = timezone.now()
    for item in source_rows:
        own_offer = next((o for o in item.offers.all() if o.seller.user_id == seller.user_id), None)
        if item.status == "accepted" and not own_offer:
            continue
        is_archived = _supplier_part_request_is_archived(item, now=market_now)
        if is_archived != bool(archived):
            continue
        request_location = getattr(item, "market_request_location", None)
        item = _decorate_part_request_for_market(
            item,
            seller_location=seller_location,
            request_location=request_location,
        )
        item.is_supplier_market_archived = is_archived
        item.supplier_market_expires_at = item.created_at + timedelta(hours=SUPPLIER_PART_REQUEST_VALIDITY_HOURS)
        # Archived requests are read-only for new/edit offers. Keep the historical
        # request and this supplier's own conversation accessible.
        # Contact details are visible only after this supplier's offer is selected.
        if not own_offer or own_offer.status != "accepted":
            organization = getattr(item, "organization", None)
            if organization:
                for field in ("phone", "email", "address"):
                    if hasattr(organization, field):
                        setattr(organization, field, "")
        if own_offer:
            expires = own_offer.price_valid_until or (own_offer.updated_at + timedelta(hours=24))
            own_offer.expires_at = expires
            own_offer.is_expired = own_offer.status == "pending" and expires <= timezone.now()
            remaining_hours = max((expires - timezone.now()).total_seconds() / 3600, 0)
            own_offer.selected_validity_hours = min(PART_OFFER_VALIDITY_HOURS, key=lambda value: abs(value - remaining_hours))
        # The card only needs our offer. Never pass competitors' offer objects to the template.
        item.__dict__.pop("active_offers", None)
        item.__dict__.pop("accepted_offer", None)
        rows.append({"request": item, "own_offer": own_offer,
                     "region_rank": item.region_rank,
                     "shipping_method_choices": _shipping_method_choices_for_rank(item.region_rank, supplier_can_use_courier)})
        item._state.fields_cache.pop("selected_offer", None)
        item._prefetched_objects_cache.pop("offers", None)
        item._state.fields_cache.pop("repair", None)

    variant_counts = {}
    for row in rows:
        if row["request"].status not in {"open", "quoted"}:
            continue
        key = _supplier_variant_key(row["request"])
        variant_counts[key] = variant_counts.get(key, 0) + 1
    for row in rows:
        item = row["request"]
        key = _supplier_variant_key(item)
        item.same_variant_request_count = variant_counts.get(key, 1) if item.status in {"open", "quoted"} else 1

    _attach_part_group_preview([row["request"] for row in rows])
    rows.sort(key=lambda row: (row["region_rank"], -row["request"].created_at.timestamp()))
    return rows


def _refresh_supplier_market_source_rows(*, query, category, archived, source_key, stale_key, lock_key):
    """Refresh expired shared snapshots off-request; never block supplier navigation."""
    close_old_connections()
    try:
        source_rows = _load_supplier_market_source_rows(query=query, category=category, archived=archived)
        cache.set(source_key, source_rows, timeout=60)
        cache.set(stale_key, source_rows, timeout=3600)
    except Exception:
        logger.exception("supplier market background refresh failed")
    finally:
        try:
            cache.delete(lock_key)
        except Exception:
            pass
        close_old_connections()


def _load_supplier_market_source_rows(*, query="", category="", archived=False):
    """Load sanitized actionable requests once for all suppliers via Redis cache."""
    from saas.services import operational_schema_for_organization
    with public_schema_context():
        organizations = list(Organization.objects.filter(
            organization_type=Organization.TYPE_WORKSHOP,
            status__in=["active", "trial"],
        ).only("id", "schema_name", "name", "city", "province", "owner_id")[:500])
    compact_q = compact_search_value(query) if query else ""
    category_names = []
    if category:
        category_names = list(PlatformCatalogItem.objects.filter(
            item_type="part_item", is_active=True, category=category
        ).values_list("name", flat=True))
    def load_organization(organization):
        schema_name = operational_schema_for_organization(organization)
        if not schema_name:
            return []
        tenant_rows = []
        try:
            with tenant_schema_context(schema_name):
                # Do not join repair/device/customer data for supplier cards. In
                # particular, customer PII is not needed in this marketplace view.
                qs = PartRequest.all_objects.select_related(
                    "organization", "selected_offer", "selected_offer__seller"
                ).prefetch_related(
                    Prefetch("offers", queryset=PartOffer.all_objects.select_related("seller"))
                ).order_by("-created_at").annotate(
                    part_name_compact=compact_db_expression("part_name"),
                    device_brand_compact=compact_db_expression("device_brand"),
                    device_model_compact=compact_db_expression("device_model"),
                ).filter(
                    organization_id=organization.pk,
                ).filter(
                    status__in=["open", "quoted", "accepted"]
                ).exclude(status__in=["fulfilled", "cancelled", "delivered"]).distinct()
                cutoff = timezone.now() - timedelta(hours=SUPPLIER_PART_REQUEST_VALIDITY_HOURS)
                qs = qs.filter(created_at__lt=cutoff) if archived else qs.filter(created_at__gte=cutoff)
                if category:
                    cat_q = Q(part_name__icontains=category)
                    for part_name in category_names:
                        cat_q |= Q(part_name__icontains=part_name)
                    qs = qs.filter(cat_q)
                if query:
                    qs = qs.filter(
                        Q(part_name__icontains=query) | Q(device_brand__icontains=query)
                        | Q(device_model__icontains=query) | Q(organization__city__icontains=query)
                        | Q(organization__province__icontains=query)
                        | Q(part_name_compact__icontains=compact_q)
                        | Q(device_brand_compact__icontains=compact_q)
                        | Q(device_model_compact__icontains=compact_q)
                    )
                request_location = None
                for item in qs[:250]:
                    if request_location is None:
                        request_location = _part_request_location(item)
                    item.market_request_location = request_location
                    item.market_source_schema = schema_name
                    item.market_source_org_id = organization.pk
                    item.market_dom_key = f"{organization.pk}-{item.pk}"
                    market_note = normalize_digits(item.note or "")
                    market_note = re.sub(r"(?<!\d)(?:\+98|0098|0)?9\d{9}(?!\d)", "[contact hidden]", market_note)
                    market_note = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[contact hidden]", market_note)
                    # Keep the sanitized note as the only note available to the supplier card.
                    item.note = market_note
                    item.market_note = market_note
                    tenant_rows.append(item)
        except Exception:
            logger.exception("supplier market schema read failed", extra={"organization_id": organization.pk, "schema": schema_name})
        return tenant_rows

    # Tenant discovery is a bounded, read-only fan-out. A small worker pool keeps
    # one slow tenant from serially delaying every supplier while staying below
    # the production PostgreSQL connection budget.
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="supplier-market") as pool:
        rows = [item for tenant_rows in pool.map(load_organization, organizations) for item in tenant_rows]
    return rows


def _market_owner_id(organization_id):
    with public_schema_context():
        return Organization.objects.filter(pk=organization_id).values_list("owner_id", flat=True).first()


def _market_user_is_org_owner(organization_id, user):
    return bool(user.is_superuser or (organization_id and _market_owner_id(organization_id) == user.pk))


def _market_internal_notice(organization_id, repair, kind, message, recipient="Workshop management"):
    notice = RepairNotification(
        organization_id=organization_id, repair=repair, kind=kind, channel="internal",
        recipient=recipient, message=message, delivery_status="manual_done",
        is_sent=True, sent_at=timezone.now(),
    )
    notice.skip_auto_organization = True
    notice.save()
    return notice


def _market_supplier_internal_notice(organization_id, message, recipient="Supplier management"):
    """Write a parts-market notice inside the supplier's own operational tenant."""
    from saas.services import operational_schema_for_organization
    with public_schema_context():
        organization = Organization.objects.filter(
            pk=organization_id,
            organization_type=Organization.TYPE_SUPPLIER,
            status__in=["active", "trial"],
        ).only("id", "schema_name").first()
        if not organization:
            return None
        schema_name = operational_schema_for_organization(organization)
        if not schema_name:
            return None
    with tenant_schema_context(schema_name):
        return _market_internal_notice(
            organization.pk, None, "waiting_part_supplier", message, recipient=recipient
        )


def _strict_part_market_fee_debit(*, organization_id, source_schema, part_request, offer, actor):
    """Debit the configured fixed fee once, in the shared schema, without partial charges."""
    from saas.models import PartMarketFeeDebit, PlatformFeatureSetting
    from saas.services import public_schema_context
    key = f"part-market:{source_schema}:{part_request.pk}"
    with public_schema_context():
        setting = PlatformFeatureSetting.current()
        if not setting.part_market_fee_enabled or setting.part_market_fee_toman <= 0:
            raise ValidationError("This offer is no longer valid for acceptance.")
        existing = PartMarketFeeDebit.objects.filter(idempotency_key=key).first()
        if existing:
            return existing
        org = Organization.objects.select_for_update().get(pk=organization_id)
        fee = Decimal(setting.part_market_fee_toman)
        before = Decimal(org.sms_credit_balance_toman or 0)
        if before < fee:
            raise ValidationError("This offer is no longer valid for acceptance.")
        after = before - fee
        org.sms_credit_balance_toman = after
        org.save(update_fields=["sms_credit_balance_toman", "updated_at"])
        return PartMarketFeeDebit.objects.create(
            organization=org, source_schema_name=source_schema,
            part_request_id=part_request.pk, part_offer_id=offer.pk,
            idempotency_key=key, amount_toman=fee,
            balance_before_toman=before, balance_after_toman=after,
            charged_by=actor,
        )


def _active_part_offers(part_request):
    now = timezone.now()
    return [
        offer for offer in part_request.offers.all()
        if getattr(offer, "quantity_available", 0)
        and (
            offer.status == "accepted"
            or (offer.status == "pending" and (offer.price_valid_until or offer.updated_at + timedelta(hours=24)) > now)
        )
    ]

def _part_offer_summary(part_request):
    offers = _active_part_offers(part_request)
    prices = [offer.unit_price for offer in offers if offer.unit_price is not None]
    accepted = next((offer for offer in offers if offer.status in {"accepted", "waiting_dispatch", "dispatched", "delivered", "returned"}), None)
    return {
        "available_count": len(offers),
        "min_price": min(prices) if prices else None,
        "max_price": max(prices) if prices else None,
        "accepted_offer": accepted or part_request.selected_offer,
        "active_offers": offers,
    }

def _supplier_organization_for_seller(seller):
    if not seller or not seller.user_id:
        return None
    return business_organization_for_user(
        seller.user,
        Organization.TYPE_SUPPLIER,
        create_if_missing=True,
    )
    org = Organization.objects.filter(
        owner_id=seller.user_id,
        organization_type=Organization.TYPE_SUPPLIER,
        status__in=["pending", "trial", "active"],
    ).first()
    if org:
        return org
    membership = (
        OrganizationMembership.objects.select_related("organization")
        .filter(
            user_id=seller.user_id,
            status="active",
            organization__organization_type=Organization.TYPE_SUPPLIER,
            organization__status__in=["pending", "trial", "active"],
        )
        .order_by("-is_primary", "id")
        .first()
    )
    if membership:
        return membership.organization
    profile = AccountProfile.objects.filter(user_id=seller.user_id, public_role="supplier").first()
    if not profile or profile.status != "active":
        return None
    name = (seller.name or profile.organization_name or profile.full_name or f"تأمین‌کننده {seller.user_id}").strip()
    org = Organization.objects.create(
        name=name,
        slug=unique_org_slug(name),
        organization_type=Organization.TYPE_SUPPLIER,
        owner_id=seller.user_id,
        status="active",
        phone=seller.phone or profile.phone,
        email=seller.email or getattr(seller.user, "email", ""),
        national_id=profile.national_code,
        license_number=profile.license_number,
        province=seller.province or profile.province,
        city=seller.city or profile.city,
        address=seller.address or profile.address,
        postal_code=profile.postal_code,
        latitude=profile.latitude,
        longitude=profile.longitude,
    )
    OrganizationMembership.objects.get_or_create(
        organization=org,
        user_id=seller.user_id,
        defaults={"role": "owner", "status": "active", "is_primary": True, "is_internal_account": False},
    )
    return org

def _normalize_place(value):
    text = normalize_digits(value or "").strip().lower()
    text = text.translate(str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "ۀ": "ه", "ة": "ه"}))
    text = re.sub(r"[\u200c\u200d\u200e\u200f\ufeff]", "", text)
    text = re.sub(r"\s+", " ", text)
    for prefix in ("استان ", "شهر ", "شهرستان "):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    return text

def _first_location_value(*values):
    for value in values:
        if (value or "").strip():
            return (value or "").strip()
    return ""

@lru_cache(maxsize=512)
def _province_for_normalized_city(normalized_city):
    """Infer a province when old supplier/workshop rows only contain city.

    A result is returned only when the city name is unambiguous in the seeded
    Iran geography catalogue.  This fixes city-only legacy profiles without
    silently assigning a wrong province.
    """
    if not normalized_city:
        return ""
    _provinces, city_options = iran_location_catalog()
    matches = {
        city.province_name
        for city in city_options
        if _normalize_place(city.name) == normalized_city
    }
    return next(iter(matches)) if len(matches) == 1 else ""

def _location_with_inferred_province(city, province):
    city = (city or "").strip()
    province = (province or "").strip()
    if city and not province:
        province = _province_for_normalized_city(_normalize_place(city))
    return city, province

def _part_request_location(part_request):
    organization = getattr(part_request, "organization", None)
    organization_id = getattr(part_request, "organization_id", None)
    city = (getattr(organization, "city", "") or "").strip()
    province = (getattr(organization, "province", "") or "").strip()
    city, province = _location_with_inferred_province(city, province)
    if not city or not province:
        # Organization location is shared by all of its requests. The market
        # builder resolves fallbacks once per tenant, not once per request card.
        workshop = WorkshopProfile.all_objects.filter(organization_id=organization_id).first() if organization_id else None
        repair_organization = getattr(getattr(part_request, "repair", None), "organization", None)
        owner_profile = None
        owner_id = getattr(organization, "owner_id", None) or getattr(repair_organization, "owner_id", None)
        if owner_id:
            owner_profile = AccountProfile.objects.filter(user_id=owner_id).first()
        city = _first_location_value(
            city,
            getattr(workshop, "city", ""),
            getattr(repair_organization, "city", ""),
            getattr(owner_profile, "city", ""),
        )
        province = _first_location_value(
            province,
            getattr(workshop, "province", ""),
            getattr(repair_organization, "province", ""),
            getattr(owner_profile, "province", ""),
        )
    city, province = _location_with_inferred_province(city, province)
    return {"city": city, "province": province, "country": "ایران"}

def _supplier_location(seller, organization=None):
    profile = AccountProfile.objects.filter(user_id=getattr(seller, "user_id", None)).first() if seller and seller.user_id else None
    city = _first_location_value(
        getattr(seller, "city", ""),
        getattr(organization, "city", ""),
        getattr(profile, "city", ""),
    )
    province = _first_location_value(
        getattr(seller, "province", ""),
        getattr(organization, "province", ""),
        getattr(profile, "province", ""),
    )
    country = _first_location_value(
        getattr(seller, "country", ""),
        getattr(organization, "country", ""),
        "ایران",
    )
    city, province = _location_with_inferred_province(city, province)
    return {"city": city, "province": province, "country": country}

def _region_match_rank(seller_location, request_location):
    seller_city = _normalize_place(seller_location.get("city"))
    request_city = _normalize_place(request_location.get("city"))
    seller_province = _normalize_place(seller_location.get("province"))
    request_province = _normalize_place(request_location.get("province"))
    seller_country = _normalize_place(seller_location.get("country") or "ایران")
    request_country = _normalize_place(request_location.get("country") or "ایران")
    if seller_city and request_city and seller_city == request_city:
        return 0, "شهر خودم"
    if seller_province and request_province and seller_province == request_province:
        return 1, "استان خودم"
    if seller_country and request_country and seller_country == request_country:
        return 2, "کشور"
    return 3, "خارج از کشور"

def _shipping_method_choices_for_rank(region_rank, supplier_can_use_courier=False):
    # Local orders are deliberately limited to pickup or motorcycle courier.
    # Remote requests must still be quoteable; previously they received no
    # choices at all, which made the quote action disappear for most suppliers.
    if region_rank == 0:
        allowed = {"pickup", "courier"}
    elif region_rank == 1:
        allowed = {"courier", "post", "tipax", "mahex", "bus"}
    else:
        allowed = {"post", "tipax", "mahex", "bus"}
    return [(value, label) for value, label in PartOffer.SHIPPING_METHOD if value in allowed]


def _device_catalog_thumbnail(part_request):
    brand = compact_search_value(getattr(part_request, "device_brand", ""))
    model = compact_search_value(getattr(part_request, "device_model", ""))
    if not model:
        return ""
    cache_key = f"parts-market:model-thumbnail:v1:{brand}:{model}"[:240]
    missing = object()
    try:
        cached = cache.get(cache_key, missing)
    except Exception:
        cached = missing
    if cached is not missing:
        return cached or ""
    item = PlatformCatalogItem.objects.filter(
        item_type="device_model", is_active=True,
    ).filter(
        Q(name__iexact=getattr(part_request, "device_model", ""))
        | Q(factory_model_name__iexact=getattr(part_request, "device_model", ""))
    ).filter(Q(parent_name__iexact=getattr(part_request, "device_brand", "")) | Q(parent__name__iexact=getattr(part_request, "device_brand", ""))).only(
        "image_url", "image_file"
    ).first()
    image = ""
    if item:
        image = item.image_url or ""
        if not image and item.image_file:
            try:
                image = item.image_file.url
            except (ValueError, OSError):
                image = ""
    try:
        cache.set(cache_key, image, 3600)
    except Exception:
        pass
    return image

def _part_category_for_name(part_name):
    name = (part_name or "").strip()
    if not name:
        return ""
    cache_key = f"parts-market:catalog-category:v1:{compact_search_value(name)[:120]}"
    missing = object()
    try:
        cached = cache.get(cache_key, missing)
    except Exception:
        cached = missing
    if cached is not missing:
        return cached or ""
    exact = PlatformCatalogItem.objects.filter(item_type="part_item", is_active=True, name__iexact=name).first()
    if exact and exact.category:
        try:
            cache.set(cache_key, exact.category, 3600)
        except Exception:
            pass
        return exact.category
    for item in PlatformCatalogItem.objects.filter(item_type="part_item", is_active=True).only("name", "category"):
        if item.name and (item.name in name or name in item.name):
            try:
                cache.set(cache_key, item.category or "", 3600)
            except Exception:
                pass
            return item.category or ""
    try:
        cache.set(cache_key, "", 3600)
    except Exception:
        pass
    return ""

def _decorate_part_request_for_market(part_request, seller_location=None, request_location=None):
    summary = _part_offer_summary(part_request)
    for key, value in summary.items():
        setattr(part_request, key, value)
    part_request.is_new_for_supplier = bool(part_request.created_at and part_request.created_at >= timezone.now() - timedelta(hours=3))
    if summary["min_price"] is not None:
        if summary["min_price"] == summary["max_price"]:
            part_request.price_range_display = f"{money_display(summary['min_price'])} تومان"
        else:
            part_request.price_range_display = f"از {money_display(summary['min_price'])} تا {money_display(summary['max_price'])} تومان"
    else:
        part_request.price_range_display = "هنوز قیمت ثبت نشده"
    part_request.part_category_display = _part_category_for_name(part_request.part_name)
    part_request.device_thumbnail = _device_catalog_thumbnail(part_request)
    display_name = f"{part_request.part_category_display} / {part_request.part_name}" if part_request.part_category_display else part_request.part_name
    part_request.part_display_label = display_name
    lower_name = (part_request.part_name or "").lower()
    part_request.show_color_dot = bool(part_request.color and ("lcd" in lower_name or "ال سی دی" in lower_name or "ال‌سی‌دی" in lower_name or "صفحه" in lower_name or "display" in lower_name))
    request_location = request_location or _part_request_location(part_request)
    part_request.request_city = request_location.get("city") or ""
    part_request.request_province = request_location.get("province") or ""
    if seller_location:
        rank, label = _region_match_rank(seller_location, request_location)
        part_request.region_rank = rank
        part_request.region_label = label
    else:
        part_request.region_rank = 9
        part_request.region_label = ""
    return part_request

def _attach_part_group_preview(part_requests):
    """Attach a compact, template-friendly list of related requested parts.

    Requests created from the multi-line part invoice share a batch_code; older
    one-off requests are grouped by the repair id. This keeps the market page
    compact while still letting users hover/tap to see the full requested list.
    """
    groups = {}
    for item in part_requests:
        key = item.batch_code or f"repair-{item.repair_id}"
        groups.setdefault(key, [])
        if item.part_name not in groups[key]:
            groups[key].append(item.part_name)
    for item in part_requests:
        names = groups.get(item.batch_code or f"repair-{item.repair_id}") or [item.part_name]
        item.group_part_names = names[:12]
        item.group_count = len(names)
        item.group_more_count = max(0, len(names) - len(item.group_part_names))
    return part_requests

def _notify_part_chat_closed(part_request, reason=None):
    state = part_chat_state(part_request)
    close_reason = (reason or state.reason or "گفتگو بسته شد.").strip()
    seller_ids = set(
        PartOffer.all_objects.filter(part_request=part_request).values_list("seller_id", flat=True)
    )
    seller_ids.update(
        PartRequestChatMessage.all_objects.filter(part_request=part_request, seller_id__isnull=False)
        .values_list("seller_id", flat=True)
    )
    publish_part_chat_state(
        part_request.pk,
        is_closed=True,
        close_reason=close_reason,
        seller_ids=seller_ids,
    )
    for seller_id in sorted(value for value in seller_ids if value):
        ensure_part_chat_closed_message(
            part_request,
            seller_id=int(seller_id),
            reason=close_reason,
        )
        groups = [
            user_group(user_id) for user_id in participant_user_ids(
                part_request, thread_seller_id=seller_id
            )
        ]
        if groups:
            publish(
                groups,
                title="گفتگوی درخواست قطعه بسته شد",
                message=close_reason,
                level="info",
                link=f"/repairs/parts-market/?chat={part_request.pk}&chat_seller={seller_id}#supplierRequests",
                event="part_chat_state",
                extra={
                    "part_request_id": part_request.pk,
                    "seller_id": seller_id,
                    "is_closed": True,
                    "close_reason": close_reason,
                },
            )

def close_open_part_requests_for_repair(repair, reason="قطعه خارج از بازار تأمین شد"):
    """Close market contact requests without recording a trade outcome."""
    now = timezone.now()
    requests = list(
        PartRequest.objects.filter(
            repair=repair,
            status__in=["open", "quoted", "accepted"],
        )
    )
    if not requests:
        return 0
    request_ids = [item.id for item in requests]
    PartOffer.objects.filter(
        part_request_id__in=request_ids,
        status__in=["pending", "accepted"],
    ).update(status="rejected")
    PartRequest.objects.filter(id__in=request_ids).update(status="cancelled", closed_at=now, updated_at=now)
    for item in requests:
        item.status = "cancelled"
        item.closed_at = now
        _notify_part_chat_closed(item, reason)
    RepairNotification.objects.create(
        repair=repair,
        kind="waiting_part_supplier",
        channel="internal",
        recipient="تأمین‌کنندگان قطعه",
        message=f"درخواست‌های قطعه قبض {repair.code} بسته شد: {reason}",
        delivery_status="manual_done",
    )
    return len(requests)

def _part_chat_access_context(user, part_request, requested_seller_id=None):
    from .part_chat import PART_MARKET_MEMBER_ROLES, platform_part_chat_enabled

    if not platform_part_chat_enabled():
        return {"allowed": False, "thread_seller": None, "disabled": True}
    if not user.is_authenticated or not part_request:
        return {"allowed": False, "thread_seller": None}
    # Technicians can manage assigned repairs and request parts, but the
    # supplier chat belongs to workshop management.  Enforce this server-side
    # as well as hiding the CTA so a copied URL cannot reopen it.
    if panel_role_for_user(user) == "technician":
        return {"allowed": False, "thread_seller": None}
    own_seller = PartSeller.objects.filter(user=user, is_active=True).first()
    if own_seller:
        if requested_seller_id and int(requested_seller_id) != own_seller.pk:
            return {"allowed": False, "thread_seller": None}
        accepted_for_this_seller = bool(
            part_request.status in {"accepted", "waiting_dispatch", "dispatched", "delivered"} and part_request.selected_offer_id
            and PartOffer.all_objects.filter(
                pk=part_request.selected_offer_id, part_request=part_request,
                seller__user_id=own_seller.user_id, status__in=["accepted", "waiting_dispatch", "dispatched", "delivered"],
            ).exists()
        )
        if accepted_for_this_seller:
            return {"allowed": True, "thread_seller": own_seller}
        return {"allowed": False, "thread_seller": None}

    requested_seller = PartSeller.objects.filter(pk=requested_seller_id, is_active=True).first() if requested_seller_id else None
    if not requested_seller:
        return {"allowed": False, "thread_seller": None}
    accepted_for_this_seller = bool(
        part_request.status in {"accepted", "waiting_dispatch", "dispatched", "delivered"} and part_request.selected_offer_id
        and PartOffer.all_objects.filter(
            pk=part_request.selected_offer_id, part_request=part_request,
            seller__user_id=requested_seller.user_id, status__in=["accepted", "waiting_dispatch", "dispatched", "delivered"],
        ).exists()
    )
    if not accepted_for_this_seller and not user.is_superuser:
        return {"allowed": False, "thread_seller": None}
    if user.is_superuser:
        return {"allowed": True, "thread_seller": requested_seller}
    if part_request.created_by_id == user.id:
        return {"allowed": True, "thread_seller": requested_seller}
    organization_id = part_request.organization_id
    owns = Organization.objects.filter(pk=organization_id, owner=user).exists()
    member = OrganizationMembership.objects.filter(
        organization_id=organization_id,
        user=user,
        status="active",
        role__in=PART_MARKET_MEMBER_ROLES,
    ).exists()
    if owns or member:
        return {"allowed": True, "thread_seller": requested_seller}
    repair_org_id = getattr(part_request.repair, "organization_id", None)
    if repair_org_id and repair_org_id != organization_id:
        owns_repair = Organization.objects.filter(pk=repair_org_id, owner=user).exists()
        member_repair = OrganizationMembership.objects.filter(
            organization_id=repair_org_id,
            user=user,
            status="active",
            role__in=PART_MARKET_MEMBER_ROLES,
        ).exists()
        if owns_repair or member_repair:
            return {"allowed": True, "thread_seller": requested_seller}
    return {"allowed": False, "thread_seller": None}

def _serialize_part_chat_message(row, user):
    if getattr(row, "is_system", False):
        sender_name = "سامانه"
    else:
        sender_name = row.sender.get_full_name() if row.sender_id and row.sender else ""
        sender_name = sender_name or (row.sender.username if row.sender_id and row.sender else "کاربر")
        if row.seller_id and row.seller and row.sender_id == row.seller.user_id:
            sender_name = row.seller.name
    return {
        "id": row.id,
        "sender": sender_name,
        "message": row.message,
        "created_at": row.created_at.strftime("%H:%M"),
        "sender_id": row.sender_id,
        "is_system": bool(getattr(row, "is_system", False)),
        "mine": bool(row.sender_id == user.pk),
    }

def _mark_part_chat_seen(part_request, user, thread_seller):
    if not user.is_authenticated:
        return 0
    unread_ids = list(
        PartRequestChatMessage.all_objects.filter(part_request=part_request, seller=thread_seller)
        .exclude(sender=user)
        .exclude(seen_by=user)
        .values_list("id", flat=True)
    )
    if unread_ids:
        through = PartRequestChatMessage.seen_by.through
        through.objects.bulk_create(
            [through(partrequestchatmessage_id=message_id, user_id=user.id) for message_id in unread_ids],
            ignore_conflicts=True,
        )
    return unread_part_chat_summary(user)[0]

def _publish_part_chat_message(part_request, row, thread_seller):
    targets = participant_user_ids(
        part_request,
        thread_seller_id=thread_seller.pk,
        sender_user_id=row.sender_id,
    )
    groups = [user_group(user_id) for user_id in targets]
    if groups:
        publish(
            groups,
            title="پیام جدید درخواست قطعه",
            message=f"برای درخواست «{part_request.part_name}» پیام تازه‌ای ثبت شد.",
            level="info",
            link=f"/repairs/parts-market/?chat={part_request.pk}&chat_seller={thread_seller.pk}#supplierRequests",
            event="part_chat",
            extra={
                "part_request_id": part_request.pk,
                "seller_id": thread_seller.pk,
                "sender_id": row.sender_id,
                "unread_delta": 1,
            },
        )

@login_required(login_url="/login/")
@require_http_methods(["GET"])
def part_chat_unread_count(request):
    from .part_chat import platform_part_chat_enabled

    if not platform_part_chat_enabled():
        return JsonResponse({"ok": False, "disabled": True, "count": 0, "error": "چت توسط مدیریت سامانه غیرفعال است."}, status=503)
    count, request_id, seller_id = unread_part_chat_summary(request.user)
    return JsonResponse({"ok": True, "count": count, "part_request_id": request_id, "seller_id": seller_id})

@login_required(login_url="/login/")
@require_http_methods(["GET", "POST"])
def part_chat_messages(request, part_request_id):
    from .part_chat import platform_part_chat_enabled

    if not platform_part_chat_enabled():
        return JsonResponse({"ok": False, "disabled": True, "error": "چت توسط مدیریت سامانه غیرفعال است."}, status=503)
    part_request = PartRequest.all_objects.select_related("repair", "organization").filter(pk=part_request_id).first()
    requested_seller_id = only_digits(request.GET.get("seller") or request.POST.get("seller"))
    access = _part_chat_access_context(request.user, part_request, requested_seller_id or None)
    if not access["allowed"]:
        return JsonResponse({"ok": False, "error": "دسترسی به این گفتگو مجاز نیست."}, status=403)
    thread_seller = access["thread_seller"]
    state = part_chat_state(part_request)
    if request.method == "POST":
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}") if request.body else request.POST
        except json.JSONDecodeError:
            payload = request.POST
        if (payload.get("action") if hasattr(payload, "get") else "") == "clear":
            if not request.user.is_superuser:
                return JsonResponse({"ok": False, "error": "حذف گفتگو فقط برای مدیر کل مجاز است."}, status=403)
            deleted, _ = PartRequestChatMessage.all_objects.filter(part_request=part_request, seller=thread_seller).delete()
            return JsonResponse({"ok": True, "deleted": deleted})
        if state.is_closed:
            return JsonResponse({"ok": False, "error": state.reason, **serialize_state(part_request)}, status=409)
        message = normalize_digits((payload.get("message") if hasattr(payload, "get") else "") or "").strip()[:1200]
        moderation = validate_chat_message(message)
        if not moderation.ok:
            return JsonResponse({"ok": False, "error": moderation.reason, "category": moderation.category}, status=400)
        if not message:
            return JsonResponse({"ok": False, "error": "متن پیام خالی است."}, status=400)
        with transaction.atomic():
            locked = PartRequest.all_objects.select_for_update().get(pk=part_request.pk)
            locked_state = part_chat_state(locked)
            if locked_state.is_closed:
                return JsonResponse({"ok": False, "error": locked_state.reason, **serialize_state(locked)}, status=409)
            row = PartRequestChatMessage.all_objects.create(
                organization_id=locked.organization_id,
                part_request=locked,
                sender=request.user,
                seller=thread_seller,
                message=message,
                is_system=False,
            )
        row.sender = request.user
        row.seller = thread_seller
        _publish_part_chat_message(part_request, row, thread_seller)
        return JsonResponse({"ok": True, "message": _serialize_part_chat_message(row, request.user), **serialize_state(part_request)})
    rows = (
        PartRequestChatMessage.all_objects.select_related("sender", "seller")
        .filter(part_request=part_request, seller=thread_seller)
        .order_by("-created_at")[:50]
    )
    remaining_unread = _mark_part_chat_seen(part_request, request.user, thread_seller)
    return JsonResponse({
        "ok": True,
        "messages": [_serialize_part_chat_message(row, request.user) for row in reversed(list(rows))],
        "remaining_unread": remaining_unread,
        **serialize_state(part_request),
    })

def _openai_repair_guidance(setting, prompt):
    provider = (setting.provider or "openai").strip().lower()
    if provider == "gemini":
        payload = {
            "model": setting.model or "gemini-3.5-flash",
            "input": prompt,
            "system_instruction": setting.system_prompt,
            "generation_config": {"max_output_tokens": max(200, int(setting.max_output_tokens or 900))},
        }
        req = Request(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": setting.api_key},
            method="POST",
        )
        with urlopen(req, timeout=max(10, int(setting.timeout_seconds or 30))) as response:
            data = json.loads(response.read().decode("utf-8"))
        if data.get("output_text"):
            return data["output_text"].strip()
        chunks = []
        for item in data.get("output", []) or []:
            for content in item.get("content", []) or []:
                if content.get("text"):
                    chunks.append(content["text"])
        return "\n".join(chunks).strip()

    if provider in {"groq", "openrouter", "deepseek"}:
        endpoint_map = {
            "groq": "https://api.groq.com/openai/v1/chat/completions",
            "openrouter": "https://openrouter.ai/api/v1/chat/completions",
            "deepseek": "https://api.deepseek.com/chat/completions",
        }
        endpoint = endpoint_map[provider]
        payload = {
            "model": setting.model or ("deepseek-chat" if provider == "deepseek" else ""),
            "messages": [
                {"role": "system", "content": setting.system_prompt},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": max(200, int(setting.max_output_tokens or 900)),
        }
        headers = {
            "Authorization": f"Bearer {setting.api_key}",
            "Content-Type": "application/json",
        }
        if provider == "openrouter":
            headers.update({"HTTP-Referer": "https://iranfixit.ir", "X-Title": "IranFixit"})
        req = Request(endpoint, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        with urlopen(req, timeout=max(10, int(setting.timeout_seconds or 30))) as response:
            data = json.loads(response.read().decode("utf-8"))
        choices = data.get("choices") or []
        if choices:
            return ((choices[0].get("message") or {}).get("content") or "").strip()
        return ""

    payload = {
        "model": setting.model,
        "instructions": setting.system_prompt,
        "input": prompt,
        "max_output_tokens": max(200, int(setting.max_output_tokens or 900)),
    }
    req = Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {setting.api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urlopen(req, timeout=max(10, int(setting.timeout_seconds or 30))) as response:
        data = json.loads(response.read().decode("utf-8"))
    if data.get("output_text"):
        return data["output_text"].strip()
    chunks = []
    for item in data.get("output", []) or []:
        for content in item.get("content", []) or []:
            if content.get("type") in {"output_text", "text"} and content.get("text"):
                chunks.append(content["text"])
    return "\n".join(chunks).strip()

@login_required(login_url="/login/")
@require_http_methods(["POST"])
def ai_repair_guidance(request):
    organization = panel_organization_for_feature(request.user, request)
    if not (request.user.is_superuser or has_module_access(organization, "ai-repair-guide")):
        return JsonResponse({"ok": False, "error": "ماژول راهنمایی با هوش مصنوعی برای این پنل فعال نیست."}, status=403)
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        payload = request.POST
    repair = None
    repair_id = only_digits(payload.get("repair_id") or "")
    if repair_id:
        repair = Repair.objects.filter(pk=repair_id).select_related("device", "device__customer").first()
    brand = normalize_digits(payload.get("device_brand") or (repair.device.brand if repair else "")).strip()
    model = normalize_digits(payload.get("device_model") or (repair.device.model if repair else "")).strip()
    issue = normalize_digits(payload.get("issue") or (repair.problem if repair else "")).strip()
    if len(issue) < 3:
        return JsonResponse({"ok": False, "error": "برای دریافت راهنمای تعمیر، ابتدا عیب دستگاه را وارد کنید."}, status=400)
    question_basis = f"{brand}|{model}|{issue}".lower()
    question_hash = hashlib.sha256(question_basis.encode("utf-8")).hexdigest()
    guidance, created = AIRepairGuidance.objects.get_or_create(
        organization=organization,
        user=request.user,
        question_hash=question_hash,
        defaults={
            "repair": repair,
            "device_brand": brand,
            "device_model": model,
            "issue_text": issue,
            "source": "cache",
        },
    )
    if guidance.answer and guidance.request_count >= 2:
        return JsonResponse({"ok": True, "cached": True, "limit_reached": True, "guidance_id": guidance.id, "answer": guidance.answer})
    if guidance.answer and not payload.get("refresh"):
        guidance.request_count = min(guidance.request_count + 1, 2)
        guidance.save(update_fields=["request_count", "updated_at"])
        return JsonResponse({"ok": True, "cached": True, "guidance_id": guidance.id, "answer": guidance.answer})
    setting = PlatformAISetting.current()
    if not setting.is_enabled or not setting.api_key:
        guidance.last_error = "OpenAI API key is not configured."
        guidance.save(update_fields=["last_error", "updated_at"])
        return JsonResponse(
            {
                "ok": False,
                "error": "اتصال هوش مصنوعی فعال نیست. از سوپرادمین وارد تنظیمات > هوش مصنوعی شوید، API Key را ثبت و گزینه فعال‌سازی را روشن کنید.",
            },
            status=503,
        )
    prompt = (
        f"دستگاه: {brand or 'نامشخص'} {model or ''}\n"
        f"عیب گزارش‌شده: {issue}\n\n"
        "پاسخ را در سه بخش بده: ۱) تست‌های اولیه، ۲) مسیر عیب‌یابی مرحله‌ای، ۳) نکات ایمنی و خطاهای رایج. "
        "اگر قطعه‌ای باید تعویض شود، اول روش تأیید خرابی را بگو."
    )
    try:
        answer = _openai_repair_guidance(setting, prompt)
    except Exception as exc:
        guidance.last_error = str(exc)[:1000]
        guidance.save(update_fields=["last_error", "updated_at"])
        return JsonResponse(
            {
                "ok": False,
                "error": "پاسخ هوش مصنوعی دریافت نشد. API Key، اعتبار حساب OpenAI، مدل انتخابی و دسترسی اینترنت سرور را در تنظیمات سوپرادمین بررسی کنید.",
            },
            status=502,
        )
    guidance.answer = answer
    guidance.source = (setting.provider or "openai")[:30]
    guidance.repair = repair or guidance.repair
    guidance.device_brand = brand
    guidance.device_model = model
    guidance.issue_text = issue
    guidance.request_count = min(guidance.request_count + (0 if created else 1), 2)
    guidance.last_error = ""
    guidance.save()
    return JsonResponse({"ok": True, "cached": False, "guidance_id": guidance.id, "answer": guidance.answer})

@login_required(login_url="/login/")
@require_http_methods(["POST"])
def ai_repair_guidance_feedback(request, guidance_id):
    guidance = get_object_or_404(AIRepairGuidance, pk=guidance_id)
    if guidance.user_id != request.user.id and not request.user.is_superuser:
        return JsonResponse({"ok": False}, status=403)
    vote = request.POST.get("vote") or ""
    if not vote and request.body:
        try:
            vote = json.loads(request.body.decode("utf-8")).get("vote", "")
        except json.JSONDecodeError:
            vote = ""
    if vote == "like":
        guidance.likes = models.F("likes") + 1
    elif vote == "dislike":
        guidance.dislikes = models.F("dislikes") + 1
    else:
        return JsonResponse({"ok": False, "error": "رأی معتبر نیست."}, status=400)
    guidance.save(update_fields=["likes", "dislikes", "updated_at"])
    return JsonResponse({"ok": True})

@login_required(login_url="/login/")
def part_offer_submitted(request):
    try:
        receipt = signing.loads((request.GET.get("result") or "").strip(), salt="part-market-offer-receipt", max_age=600)
    except signing.BadSignature:
        return redirect("repairs:parts_market")
    if str(receipt.get("user_id")) != str(request.user.pk):
        return redirect("repairs:parts_market")
    return render(request, "repairs/part_offer_submitted.html", {
        "part_name": receipt.get("part_name", ""),
        "unit_price": receipt.get("unit_price", "0"),
        "validity_hours": receipt.get("validity_hours", 0),
    })


@login_required(login_url="/login/")
def parts_market(request):
    caps = panel_capabilities_for_user(request.user)
    role = caps.get("role")
    support_supplier_org = getattr(request, "organization", None) if request.user.is_superuser and getattr(getattr(request, "organization", None), "organization_type", "") == Organization.TYPE_SUPPLIER else None
    if support_supplier_org:
        role = "seller"
    is_seller = role == "seller"
    if request.method == "GET" and request.GET.get("fragment") == "market" and not is_seller:
        return HttpResponseForbidden("این بخش فقط برای پنل تأمین‌کننده در دسترس است.")
    seller_user = support_supplier_org.owner if support_supplier_org and support_supplier_org.owner_id else request.user
    seller = _seller_profile_for_user(seller_user) if is_seller else None
    supplier_org = _supplier_organization_for_seller(seller) if is_seller else None
    supplier_active_modules = active_module_codes_for(supplier_org) if supplier_org else set()
    supplier_can_use_courier = "courier" in supplier_active_modules
    if is_seller and not seller:
        return HttpResponseForbidden("حساب فروشنده فعال یا متصل به پروفایل فروشنده نیست.")

    action = request.POST.get("action", "") if request.method == "POST" else ""
    if request.method == "POST" and action in LEGACY_MARKET_TRADE_ACTIONS:
        return HttpResponse(
            "ثبت پرداخت، ارسال، تحویل و مرجوعی معامله در بازار قطعه غیرفعال است. ادامهٔ معامله مستقیم بین دو طرف انجام می‌شود.",
            status=410,
        )
    workshop_org = None if is_seller else panel_organization_for_feature(request.user, request)
    if request.method == "POST" and is_seller:
        # Preserve the short-lived market cache for validation/errors. A successful
        # quote invalidates after commit; its confirmation response avoids forcing
        # the next request to scan every tenant before telling the seller it worked.
        if action != "offer_save":
            try:
                cache.set(
                    f"parts-market:supplier-version:{seller.user_id}",
                    secrets.token_urlsafe(12),
                    timeout=86400,
                )
            except Exception:
                pass
        if action == "seller_profile_save":
            new_name = normalize_digits(request.POST.get("name", "")).strip() or seller.name
            if PartSeller.objects.filter(organization=supplier_org, name=new_name).exclude(pk=seller.pk).exists():
                messages.error(request, "این نام فروشگاه قبلاً برای تأمین‌کننده دیگری ثبت شده است.")
                return redirect("repairs:parts_market")
            seller.organization = supplier_org
            seller.name = new_name
            seller.phone = normalize_phone(request.POST.get("phone", "")) or seller.phone
            seller.email = normalize_digits(request.POST.get("email", "")).strip()
            try:
                _save_supplier_location_from_request(request, seller=seller, supplier_org=supplier_org, seller_user=seller_user)
            except ValidationError as exc:
                messages.error(request, "؛ ".join(exc.messages))
                return redirect("repairs:parts_market")
            seller.working_hours = normalize_digits(request.POST.get("working_hours", "")).strip()
            seller.store_description = normalize_digits(request.POST.get("store_description", "")).strip()
            seller.note = normalize_digits(request.POST.get("note", "")).strip()
            seller.is_open_for_visits = request.POST.get("is_open_for_visits") == "on"
            seller.save(update_fields=[
                "name", "phone", "email", "province", "city", "address", "latitude", "longitude", "working_hours",
                "organization", "store_description", "note", "is_open_for_visits", "updated_at",
            ])
            messages.success(request, "اطلاعات فروشگاه تأمین‌کننده ذخیره شد.")
            return redirect("repairs:parts_market")
        if action == "offer_save":
            source_schema = (request.POST.get("source_schema") or "").strip()
            source_org_id = only_digits(request.POST.get("source_org_id") or "")
            organization, trusted_schema = _trusted_market_request_context(source_schema, source_org_id)
            if not organization:
                return HttpResponseForbidden("This action is restricted to the organization owner.")
            requested_shipping_method = (request.POST.get("shipping_method") or "").strip()
            if requested_shipping_method not in dict(PartOffer.SHIPPING_METHOD):
                messages.error(request, "روش ارسال انتخاب‌شده معتبر نیست.")
                return redirect("repairs:parts_market")
            try:
                with transaction.atomic(), tenant_schema_context(trusted_schema):
                    part_request = get_object_or_404(
                        PartRequest.all_objects.select_related("organization", "repair"),
                        pk=only_digits(request.POST.get("part_request_id")),
                        organization_id=organization.pk,
                    )
                    if not part_request.is_open_for_offers:
                        messages.error(request, "این درخواست دیگر پیشنهاد نمی‌پذیرد؛ وضعیت درخواست را تازه‌سازی کنید.")
                        return redirect("repairs:parts_market")
                    if _supplier_part_request_is_archived(part_request):
                        messages.error(request, "مهلت ۴۸ساعتهٔ این درخواست پایان یافته و امکان ثبت یا ویرایش پیشنهاد جدید وجود ندارد.")
                        return redirect("repairs:parts_market")
                    seller_mirror, _ = PartSeller.objects.update_or_create(
                        user_id=seller.user_id,
                        defaults={"organization_id": supplier_org.pk, "name": seller.name,
                                  "phone": seller.phone, "email": seller.email,
                                  "province": seller.province, "city": seller.city,
                                  "address": seller.address, "working_hours": seller.working_hours,
                                  "store_description": seller.store_description,
                                  "default_warranty_days": seller.default_warranty_days,
                                  "warranty_terms": seller.warranty_terms,
                                  "is_open_for_visits": seller.is_open_for_visits,
                                  "is_active": True},
                    )
                    seller_location = _supplier_location(seller, supplier_org)
                    decorated_request = _decorate_part_request_for_market(part_request, seller_location=seller_location)
                    allowed_shipping_methods = dict(_shipping_method_choices_for_rank(decorated_request.region_rank, supplier_can_use_courier))
                    if requested_shipping_method not in allowed_shipping_methods:
                        messages.error(request, "روش ارسال انتخاب‌شده برای محدودهٔ این درخواست مجاز نیست.")
                        return redirect("repairs:parts_market")
                    unit_price = positive_money(request.POST.get("unit_price"))
                    quantity_available = positive_int(request.POST.get("quantity_available"))
                    shipping_cost = 0 if request.POST.get("free_shipping") == "on" else positive_money(request.POST.get("shipping_cost"))
                    if unit_price <= 0 or quantity_available <= 0:
                        messages.error(request, "مبلغ پیشنهادی و موجودی باید عدد معتبر و بزرگ‌تر از صفر باشند.")
                        return redirect("repairs:parts_market")
                    validity_raw = only_digits(request.POST.get("validity_hours") or "")
                    try:
                        validity_hours = int(validity_raw)
                    except (TypeError, ValueError):
                        validity_hours = 0
                    if validity_hours not in PART_OFFER_VALIDITY_HOURS:
                        messages.error(request, "مدت اعتبار قیمت را از گزینه‌های فرم انتخاب کنید.")
                        return redirect("repairs:parts_market")
                    warranty_raw = only_digits(request.POST.get("warranty_days", ""))
                    warranty_days = int(warranty_raw) if warranty_raw else seller.default_warranty_days
                    if warranty_days > 3650:
                        messages.error(request, "مدت ضمانت نمی‌تواند بیشتر از ۳۶۵۰ روز باشد.")
                        return redirect("repairs:parts_market")
                    offer, _ = PartOffer.all_objects.update_or_create(
                        part_request=part_request, seller=seller_mirror,
                        defaults={
                            "organization_id": part_request.organization_id,
                            "unit_price": unit_price, "shipping_cost": shipping_cost,
                            "quantity_available": quantity_available,
                            "quality": request.POST.get("quality") if request.POST.get("quality") in dict(PartOffer.QUALITY) else "any",
                            "manufacturer": normalize_digits(request.POST.get("manufacturer", "")).strip(),
                            "part_model": normalize_digits(request.POST.get("part_model", "")).strip(),
                            "color": normalize_digits(request.POST.get("color", "")).strip(),
                            "delivery_speed": request.POST.get("delivery_speed") if request.POST.get("delivery_speed") in dict(PartOffer.DELIVERY_SPEED) else "today",
                            "delivery_date": normalize_digits(request.POST.get("delivery_date", "")).strip(),
                            "shipping_method": requested_shipping_method,
                            "delivery_time": normalize_digits(request.POST.get("delivery_time", "")).strip(),
                            "warranty_days": warranty_days,
                            "warranty_terms": seller.warranty_terms,
                            "price_valid_until": timezone.now() + timedelta(hours=validity_hours),
                            "note": normalize_digits(request.POST.get("note", "")).strip(),
                            "status": "pending",
                        },
                    )
                    if part_request.status == "open":
                        PartRequest.all_objects.filter(pk=part_request.pk, status="open").update(status="quoted", updated_at=timezone.now())
                    notification = RepairNotification(
                        organization_id=part_request.organization_id, repair=part_request.repair,
                        kind="part_offer_received", channel="internal", recipient="Workshop management",
                        message=f"A supplier submitted a quote for {part_request.part_name}.",
                        delivery_status="manual_done", is_sent=True, sent_at=timezone.now(),
                    )
                    notification.skip_auto_organization = True
                    notification.save()
                try:
                    cache.set(
                        f"parts-market:supplier-version:{seller.user_id}",
                        secrets.token_urlsafe(12),
                        timeout=86400,
                    )
                except Exception:
                    pass
                applied_count = 1
                if request.POST.get("apply_same_price") == "on":
                    matching_rows = _supplier_market_requests(
                        seller, seller_location, supplier_can_use_courier=supplier_can_use_courier,
                    )
                    peer_candidates = [
                        peer_row for peer_row in matching_rows
                        if _supplier_variant_key(peer_row["request"]) == _supplier_variant_key(part_request)
                        and not (peer_row["request"].market_source_org_id == organization.pk and peer_row["request"].pk == part_request.pk)
                    ]
                    for peer_row in peer_candidates[:100]:
                        peer = peer_row["request"]
                        peer_org, peer_schema = _trusted_market_request_context(
                            peer.market_source_schema, peer.market_source_org_id,
                        )
                        if not peer_org or not peer_schema:
                            continue
                        try:
                            with transaction.atomic(), tenant_schema_context(peer_schema):
                                target = PartRequest.all_objects.select_related("organization", "repair").filter(
                                    pk=peer.pk, organization_id=peer_org.pk,
                                ).first()
                                if not target or not target.is_open_for_offers or _supplier_part_request_is_archived(target):
                                    continue
                                if _supplier_variant_key(target) != _supplier_variant_key(part_request):
                                    continue
                                target_market = _decorate_part_request_for_market(target, seller_location=seller_location)
                                target_methods = dict(_shipping_method_choices_for_rank(target_market.region_rank, supplier_can_use_courier))
                                if requested_shipping_method not in target_methods:
                                    continue
                                peer_seller, _ = PartSeller.objects.update_or_create(
                                    user_id=seller.user_id,
                                    defaults={"organization_id": supplier_org.pk, "name": seller.name,
                                              "phone": seller.phone, "email": seller.email,
                                              "province": seller.province, "city": seller.city,
                                              "address": seller.address, "working_hours": seller.working_hours,
                                              "store_description": seller.store_description,
                                              "default_warranty_days": seller.default_warranty_days,
                                              "warranty_terms": seller.warranty_terms,
                                              "is_open_for_visits": seller.is_open_for_visits, "is_active": True},
                                )
                                peer_offer, _ = PartOffer.all_objects.update_or_create(
                                    part_request=target, seller=peer_seller,
                                    defaults={
                                        "organization_id": target.organization_id,
                                        "unit_price": unit_price, "shipping_cost": shipping_cost,
                                        "quantity_available": quantity_available,
                                        "quality": request.POST.get("quality") if request.POST.get("quality") in dict(PartOffer.QUALITY) else "any",
                                        "manufacturer": normalize_digits(request.POST.get("manufacturer", "")).strip(),
                                        "part_model": normalize_digits(request.POST.get("part_model", "")).strip(),
                                        "color": normalize_digits(request.POST.get("color", "")).strip(),
                                        "delivery_speed": request.POST.get("delivery_speed") if request.POST.get("delivery_speed") in dict(PartOffer.DELIVERY_SPEED) else "today",
                                        "delivery_date": normalize_digits(request.POST.get("delivery_date", "")).strip(),
                                        "shipping_method": requested_shipping_method,
                                        "delivery_time": normalize_digits(request.POST.get("delivery_time", "")).strip(),
                                        "warranty_days": warranty_days, "warranty_terms": seller.warranty_terms,
                                        "price_valid_until": timezone.now() + timedelta(hours=validity_hours),
                                        "note": normalize_digits(request.POST.get("note", "")).strip(),
                                        "status": "pending",
                                    },
                                )
                                if target.status == "open":
                                    PartRequest.all_objects.filter(pk=target.pk, status="open").update(status="quoted", updated_at=timezone.now())
                                notice = RepairNotification(
                                    organization_id=target.organization_id, repair=target.repair,
                                    kind="part_offer_received", channel="internal", recipient="Workshop management",
                                    message=f"A supplier submitted a quote for {target.part_name}.",
                                    delivery_status="manual_done", is_sent=True, sent_at=timezone.now(),
                                )
                                notice.skip_auto_organization = True
                                notice.save()
                                applied_count += 1
                        except Exception:
                            logger.exception("supplier matching quote fan-out failed", extra={"organization_id": peer_org.pk})
                            continue
                try:
                    cache.delete(f"supplier-dashboard:offers:v1:{seller.user_id}")
                except Exception:
                    pass
                if applied_count > 1 and len(peer_candidates) > 100:
                    messages.warning(request, f"قیمت یکسان برای {applied_count} درخواست مشابه ثبت شد؛ به‌دلیل محدودیت ایمن پردازش، {len(peer_candidates) - 100} درخواست مشابه دیگر را جداگانه قیمت‌گذاری کنید.")
                if applied_count > 1:
                    messages.success(request, f"قیمت یکسان برای {applied_count} درخواستِ دقیقاً هم‌قطعه ثبت شد.")
                else:
                    messages.success(request, "پیشنهاد شما با موفقیت برای تعمیرگاه ارسال شد.")
                receipt = signing.dumps({
                    "user_id": request.user.pk,
                    "part_name": part_request.part_name,
                    "unit_price": str(offer.unit_price),
                    "validity_hours": validity_hours,
                }, salt="part-market-offer-receipt")
                return redirect(f"{reverse('repairs:part_offer_submitted')}?result={quote(receipt)}")
            except (ValidationError, ValueError) as exc:
                messages.error(request, "; ".join(getattr(exc, "messages", [str(exc)])))
            return redirect("repairs:parts_market")
        if action == "offer_withdraw":
            source_schema = (request.POST.get("source_schema") or "").strip()
            source_org_id = only_digits(request.POST.get("source_org_id") or "")
            organization, trusted_schema = _trusted_market_request_context(source_schema, source_org_id)
            if not organization:
                return HttpResponseForbidden("This action is restricted to the organization owner.")
            with transaction.atomic(), tenant_schema_context(trusted_schema):
                offer = get_object_or_404(PartOffer.all_objects.select_related("part_request"), pk=request.POST.get("offer_id"), part_request__organization_id=organization.pk, seller__user_id=seller.user_id)
                if offer.status in {"accepted", "waiting_dispatch", "dispatched", "delivered"}:
                    messages.error(request, "The requested action could not be completed. Please check the offer status and try again.")
                else:
                    offer.status = "withdrawn"
                    offer.save(update_fields=["status", "updated_at"])
                    if not PartOffer.all_objects.filter(part_request=offer.part_request, status="pending").exists():
                        PartRequest.all_objects.filter(pk=offer.part_request_id, status="quoted").update(status="open")
                    messages.success(request, "Your quote has been withdrawn.")
            return redirect("repairs:parts_market")
    if request.method == "POST" and not is_seller:
        if action == "accept_offer":
            if not _market_user_is_org_owner(getattr(workshop_org, "pk", None), request.user):
                return HttpResponseForbidden("This action is restricted to the organization owner.")
            try:
                with transaction.atomic():
                    offer = get_object_or_404(
                        PartOffer.objects.select_for_update().select_related("part_request", "part_request__repair", "seller"),
                        pk=only_digits(request.POST.get("offer_id")),
                    )
                    part_request = PartRequest.objects.select_for_update().get(pk=offer.part_request_id)
                    if offer.status != "pending" or not part_request.is_open_for_offers or _supplier_part_request_is_archived(part_request):
                        raise ValidationError("This offer is no longer valid for acceptance.")
                    expires = offer.price_valid_until or (offer.updated_at + timedelta(hours=24))
                    if expires <= timezone.now():
                        raise ValidationError("This offer is no longer valid for acceptance.")
                    if offer.quantity_available < part_request.quantity:
                        raise ValidationError("The supplier's available quantity is below the requested quantity.")
                    if request.POST.get("accept_terms") != "on":
                        raise ValidationError("This offer is no longer valid for acceptance.")
                    if not workshop_org or part_request.organization_id != workshop_org.pk:
                        raise ValidationError("This offer is no longer valid for acceptance.")
                    _strict_part_market_fee_debit(
                        organization_id=part_request.organization_id,
                        source_schema=getattr(connection, "schema_name", ""),
                        part_request=part_request, offer=offer, actor=request.user,
                    )
                    rejected_supplier_ids = list(
                        PartOffer.objects.filter(part_request=part_request, status="pending")
                        .exclude(pk=offer.pk)
                        .values_list("seller__user_id", flat=True)
                    )
                    PartOffer.objects.filter(part_request=part_request).exclude(pk=offer.pk).update(status="rejected")
                    offer.status = "accepted"
                    offer.save(update_fields=["status", "updated_at"])
                    part_request.selected_offer = offer
                    part_request.status = "accepted"
                    part_request.closed_at = None
                    part_request.save(update_fields=["selected_offer", "status", "closed_at", "updated_at"])
                    repair = part_request.repair
                    repair.result_note = "\n".join(x for x in [repair.result_note, f"انتخاب پیشنهاد برای شروع ارتباط با تأمین‌کننده: {part_request.part_name}"] if x)
                    repair.save(update_fields=["result_note"])
                    _market_internal_notice(part_request.organization_id, repair, "part_offer_accepted", f"Part offer accepted for {part_request.part_name}.", recipient=offer.seller.phone or offer.seller.name)
                    _market_supplier_internal_notice(
                        offer.seller.organization_id,
                        f"پیشنهاد شما برای «{part_request.part_name}» انتخاب شد. اطلاعات تماس تعمیرگاه برای هماهنگی مستقیم در دسترس است؛ سامانه خریدار یا فروشنده معامله نیست.",
                    )
                    from .realtime import publish_to_user
                    for supplier_user_id in set(rejected_supplier_ids):
                        if supplier_user_id and supplier_user_id != offer.seller.user_id:
                            publish_to_user(
                                supplier_user_id,
                                title="پیشنهاد قطعه انتخاب نشد",
                                message=f"تعمیرگاه پیشنهاد دیگری را برای «{part_request.part_name}» انتخاب کرد.",
                                level="info",
                                link="/repairs/parts-market/",
                                event="part_offer_not_selected",
                            )
                messages.success(request, "پیشنهاد برای ارتباط انتخاب شد؛ اطلاعات تماس دو طرف باز شد. کارمزد اتصال یک‌بار کسر شد و خریدوفروش را دو طرف بیرون از سامانه انجام می‌دهند.")
            except (ValidationError, ValueError) as exc:
                messages.error(request, "; ".join(getattr(exc, "messages", [str(exc)])))
            return redirect("repairs:parts_market")

        if action == "request_cancel":
            if not _market_user_is_org_owner(getattr(workshop_org, "pk", None), request.user):
                return HttpResponseForbidden("Only the workshop owner may close a part request.")
            part_request = get_object_or_404(PartRequest, pk=request.POST.get("part_request_id"))
            if part_request.organization_id != getattr(workshop_org, "pk", None):
                return HttpResponseForbidden("This part request belongs to another workshop.")
            if part_request.status in {"cancelled", "fulfilled"}:
                messages.info(request, "این درخواست قبلاً بسته شده است.")
                return redirect("repairs:parts_market")
            with transaction.atomic():
                part_request = PartRequest.objects.select_for_update().get(pk=part_request.pk)
                if part_request.status in {"cancelled", "fulfilled"}:
                    messages.info(request, "این درخواست قبلاً بسته شده است.")
                    return redirect("repairs:parts_market")
                part_request.status = "cancelled"
                part_request.closed_at = timezone.now()
                part_request.save(update_fields=["status", "closed_at", "updated_at"])
                PartOffer.objects.filter(
                    part_request=part_request,
                    status__in=["pending", "accepted", "waiting_dispatch", "dispatched", "returned"],
                ).update(status="rejected")
                _notify_part_chat_closed(part_request, CLOSED_STATUS_REASONS["cancelled"])
            messages.success(request, "درخواست ارتباط بسته شد؛ هیچ خرید یا پرداختی در سامانه ثبت نشد.")
            return redirect("repairs:parts_market")
        if action == "seller_account_create":
            messages.error(request, "تأمین‌کننده باید از ثبت‌نام عمومی حساب مستقل بسازد و پس از تأیید سوپرادمین فعال شود.")
            return redirect("repairs:parts_market")

        return HttpResponseForbidden("عملیات مجاز نیست.")

    q = normalize_digits(request.GET.get("q", "")).strip()
    supplier_archive_mode = request.GET.get("archive") == "1"
    status_filter = request.GET.get("status", "")
    repair_id_filter = only_digits(request.GET.get("repair_id", ""))
    part_category_filter = normalize_digits(request.GET.get("part_category", "")).strip()
    part_category_choices = list(PlatformCatalogItem.objects.filter(item_type="part_category", is_active=True).order_by("sort_order", "name"))
    if is_seller:
        seller_location = _supplier_location(seller, supplier_org)
        all_request_rows = _supplier_market_requests(
            seller, seller_location, query=q, category=part_category_filter,
            supplier_can_use_courier=supplier_can_use_courier, archived=supplier_archive_mode,
        )
        if not supplier_archive_mode and (q or part_category_filter):
            all_variant_rows = _supplier_market_requests(
                seller, seller_location, supplier_can_use_courier=supplier_can_use_courier,
            )
            variant_counts = {}
            for variant_row in all_variant_rows:
                key = _supplier_variant_key(variant_row["request"])
                variant_counts[key] = variant_counts.get(key, 0) + 1
            for row in all_request_rows:
                row["request"].same_variant_request_count = variant_counts.get(_supplier_variant_key(row["request"]), 1)
        city_total = sum(1 for row in all_request_rows if row["region_rank"] == 0)
        province_total = sum(1 for row in all_request_rows if row["region_rank"] == 1)
        country_total = sum(1 for row in all_request_rows if row["region_rank"] >= 2)
        page_obj = Paginator(all_request_rows, 60).get_page(request.GET.get("page"))
        request_rows = list(page_obj.object_list)
        city_rows = [row for row in request_rows if row["region_rank"] == 0]
        province_rows = [row for row in request_rows if row["region_rank"] == 1]
        country_rows = [row for row in request_rows if row["region_rank"] >= 2]
        supplier_ads = []
        today_start = timezone.localtime(timezone.now()).replace(hour=0, minute=0, second=0, microsecond=0)
        own_offers = [row["own_offer"] for row in all_request_rows if row["own_offer"]]
        supplier_report = {
            "visible_requests": len(all_request_rows),
            "unquoted_requests": 0 if supplier_archive_mode else sum(1 for row in all_request_rows if not row["own_offer"]),
            "city_requests": city_total, "province_requests": province_total, "country_requests": country_total,
            "my_total_offers": len(own_offers),
            "my_today_offers": sum(1 for offer in own_offers if offer.created_at >= today_start),
            "my_pending_offers": sum(1 for offer in own_offers if offer.status == "pending"),
            "my_selected_contacts": sum(1 for offer in own_offers if offer.status == "accepted"),
        }
        iran_provinces, iran_city_map = province_city_choices()
        supplier_context = {
            "seller": seller, "iran_provinces": iran_provinces, "iran_city_map": iran_city_map,
            "supplier_is_owner": bool(request.user.is_superuser or (supplier_org and supplier_org.owner_id == request.user.pk)),
            "supplier_org": supplier_org, "supplier_sms_credit": getattr(supplier_org, "sms_credit_balance_toman", 0) if supplier_org else 0,
            "seller_location": seller_location, "request_rows": request_rows, "city_rows": city_rows,
            "province_rows": province_rows, "country_rows": country_rows, "supplier_ads": supplier_ads,
            "part_category_choices": part_category_choices,
            "platform_part_colors": PlatformCatalogItem.objects.filter(item_type="device_color", is_active=True).order_by("sort_order", "name"),
            "quality_choices": PartOffer.QUALITY, "delivery_speed_choices": PartOffer.DELIVERY_SPEED,
            "shipping_method_choices": PartOffer.SHIPPING_METHOD, "supplier_can_use_courier": supplier_can_use_courier,
            "offer_validity_choices": [(hours, f"{hours} ساعت") for hours in PART_OFFER_VALIDITY_HOURS],
            "supplier_active_modules": supplier_active_modules, "open_count": 0 if supplier_archive_mode else sum(1 for row in all_request_rows if row["request"].is_open_for_offers),
            "nearby_count": city_total, "province_count": province_total, "country_count": country_total,
            "page_obj": page_obj,
            "my_offer_count": len(own_offers), "accepted_count": supplier_report["my_selected_contacts"],
            "supplier_report": supplier_report, "filters": {"q": q, "part_category": part_category_filter},
            "supplier_archive_mode": supplier_archive_mode,
            "open_saas_invoices": _open_saas_invoices_for_user(request.user), "chat_quick_role": "supplier",
        }
        if request.method == "GET" and request.GET.get("fragment") == "market":
            html = render_to_string("repairs/parts_market_seller.html", supplier_context, request=request)
            response = JsonResponse({"ok": True, "html": html, "updated_at": timezone.now().isoformat()})
            response["Cache-Control"] = "private, no-store"
            return response
        return render(request, "repairs/parts_market_seller.html", supplier_context)

    requests_qs = _part_request_queryset().annotate(
        part_name_compact=compact_db_expression("part_name"),
        device_brand_compact=compact_db_expression("device_brand"),
        device_model_compact=compact_db_expression("device_model"),
    )
    if status_filter:
        requests_qs = requests_qs.filter(status=status_filter)
    else:
        # `fulfilled` is retained only for legacy records; it no longer means
        # that a sale/payment was completed by the platform.
        requests_qs = requests_qs.filter(status__in=["open", "quoted", "accepted"])
    if repair_id_filter:
        requests_qs = requests_qs.filter(repair_id=repair_id_filter)
    if q:
        compact_q = compact_search_value(q)
        requests_qs = requests_qs.filter(
            Q(part_name__icontains=q)
            | Q(device_brand__icontains=q)
            | Q(device_model__icontains=q)
            | Q(repair__code__icontains=q)
            | Q(offers__seller__name__icontains=q)
            | Q(part_name_compact__icontains=compact_q)
            | Q(device_brand_compact__icontains=compact_q)
            | Q(device_model_compact__icontains=compact_q)
        ).distinct()
    part_request_rows = [_decorate_part_request_for_market(item) for item in requests_qs[:200]]
    _attach_part_group_preview(part_request_rows)
    part_request_rows.sort(key=lambda item: (0 if item.status in {"open", "quoted"} else 1, -item.created_at.timestamp()))
    active_offer_qs = PartOffer.objects.filter(status__in=["pending", "accepted"]).exclude(part_request__status__in=["cancelled", "fulfilled"])
    return render(
        request,
        "repairs/parts_market_workshop.html",
        {
            "part_requests": part_request_rows,
            "sellers": part_sellers_for_workshop(workshop_org),
            "unlinked_sellers": part_sellers_for_workshop(workshop_org).filter(user__isnull=True),
            "status_choices": PartRequest.STATUS,
            "filters": {"q": q, "status": status_filter, "repair_id": repair_id_filter},
            "open_count": PartRequest.objects.filter(status__in=["open", "quoted"]).count(),
            "quoted_count": PartRequest.objects.filter(status="quoted").count(),
            "accepted_count": PartRequest.objects.filter(status="accepted").count(),
            "seller_count": part_sellers_for_workshop(workshop_org).filter(user__isnull=False).count(),
            "active_offer_count": active_offer_qs.count(),
            "can_manage_sellers": False,
            "is_workshop_owner": _market_user_is_org_owner(getattr(workshop_org, "pk", None), request.user),
            "part_market_fee_setting": __import__("saas.models", fromlist=["PlatformFeatureSetting"]).PlatformFeatureSetting.current(),
            "offer_validity_choices": [(hours, f"{hours} ساعت") for hours in PART_OFFER_VALIDITY_HOURS],
            "chat_quick_role": "workshop",
        },
    )

__all__ = ['platform_part_catalog_context', 'make_part_batch_code', '_parts_market_or_catalog_redirect', '_catalog_values', '_master_part_is_compatible', 'repair_parts_invoice', 'repair_waiting_part', '_seller_profile_for_user', 'supplier_store_profile', 'supplier_dashboard', 'supplier_settings', '_open_saas_invoices_for_user', '_part_request_queryset', '_active_part_offers', '_part_offer_summary', '_supplier_organization_for_seller', '_normalize_place', '_first_location_value', '_province_for_normalized_city', '_location_with_inferred_province', '_part_request_location', '_supplier_location', '_region_match_rank', '_shipping_method_choices_for_rank', '_part_category_for_name', '_decorate_part_request_for_market', '_attach_part_group_preview', '_notify_part_chat_closed', 'close_open_part_requests_for_repair', '_part_chat_access_context', '_serialize_part_chat_message', '_mark_part_chat_seen', '_publish_part_chat_message', 'part_chat_unread_count', 'part_chat_messages', '_openai_repair_guidance', 'ai_repair_guidance', 'ai_repair_guidance_feedback', 'parts_market']
