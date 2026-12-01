"""Help centre and searchable device/part catalogue endpoints.

Generated from the former monolithic ``repairs.views`` module.
"""

from .view_support import *
from .security import public_app_cors

@login_required(login_url="/login/")
def help_center(request):
    from .help_content import HELP_TOPICS

    sections = [
        {"title": "پذیرش و تعمیر", "icon": "wrench", "items": []},
        {"title": "مشتری، همکار و انبار", "icon": "users-round", "items": []},
        {"title": "مالی و حسابداری", "icon": "landmark", "items": []},
        {"title": "گزارش و کنترل", "icon": "chart-no-axes-combined", "items": []},
        {"title": "حساب، خرید و تنظیمات", "icon": "settings-2", "items": []},
    ]
    for key, topic in HELP_TOPICS.items():
        item = {"key": key, **topic}
        if key.startswith("billing:"):
            target = 2
        elif key.startswith("saas:") or key in {"repairs:workshop", "repairs:settings", "repairs:migration", "repairs:sms_event_settings"}:
            target = 4
        elif key in {"repairs:reports", "repairs:customer_debtors", "repairs:inventory_reports", "repairs:notifications"}:
            target = 3
        elif key in {"repairs:customers_advanced", "repairs:customer_profile", "repairs:technicians", "repairs:inventory", "repairs:inventory_returns", "repairs:people", "repairs:parts_market", "repairs:supplier_store_profile"}:
            target = 1
        else:
            target = 0
        sections[target]["items"].append(item)
    total_topics = sum(len(section["items"]) for section in sections)
    return render(request, "repairs/help_center.html", {"help_sections": sections, "help_topic_count": total_topics})

@public_app_cors
@require_http_methods(["GET"])
def device_catalog_search(request):
    """Unified master repository for public wizard and workshop reception.

    Results are merged from the shared platform catalog, reviewed tenant records,
    and the bundled read-only TAC database, so the UI does not depend on a live
    third-party API.
    """
    query = normalize_digits(request.GET.get("q", "")).strip()
    brand = normalize_digits(request.GET.get("brand", "")).strip()
    mode = (request.GET.get("mode") or "search").strip().lower()
    master_only = (request.GET.get("source") or "").strip().lower() == "master"
    if not request.user.is_authenticated:
        if mode not in {"brands", "models"}:
            return JsonResponse({"ok": False, "error": "فقط جستجوی برند و مدل مخزن مرکزی عمومی است."}, status=403)
        # The public repair request only needs the platform catalogue. Do not
        # expose tenant-local TAC identities or any tenant-specific device data.
        master_only = True
    device_type = normalize_digits(request.GET.get("device_type", "")).strip()
    try:
        # Large brands such as Samsung legitimately have far more than 120
        # models in the master repository. Keep a defensive ceiling while
        # allowing the reception selector to receive the complete brand list.
        limit = max(5, min(int(request.GET.get("limit", 40)), 2000))
    except (TypeError, ValueError):
        limit = 40
    if mode == "brands":
        results = brand_options(query=query, limit=limit, master_only=master_only, device_type=device_type)
    elif mode == "models":
        results = model_options(brand=brand, query=query, limit=limit, master_only=master_only, device_type=device_type)
    else:
        results = search_devices(query=query, brand=brand, limit=limit)
    return JsonResponse({"ok": True, "mode": mode, "results": results})

@login_required(login_url="/login/")
@require_http_methods(["GET"])
def part_catalog_search(request):
    query = normalize_digits(request.GET.get("q", "")).strip()
    brand = normalize_digits(request.GET.get("brand", "")).strip()
    model_name = normalize_digits(request.GET.get("model", "")).strip()
    rows = PlatformCatalogItem.objects.filter(item_type="part_item", is_active=True).annotate(
        name_compact=compact_db_expression("name"),
        category_compact=compact_db_expression("category"),
        models_compact=compact_db_expression("compatible_models"),
        brands_compact=compact_db_expression("compatible_brands"),
    )
    if query:
        compact_q = compact_search_value(query)
        rows = rows.filter(
            models.Q(name__icontains=query)
            | models.Q(category__icontains=query)
            | models.Q(code__icontains=query)
            | models.Q(compatible_models__icontains=query)
            | models.Q(compatible_brands__icontains=query)
            | models.Q(name_compact__icontains=compact_q)
            | models.Q(category_compact__icontains=compact_q)
            | models.Q(models_compact__icontains=compact_q)
            | models.Q(brands_compact__icontains=compact_q)
        )
    # Compatibility values are comma-separated free text in the master catalog.
    # Prefer matching rows, but still return generic parts with empty compatibility.
    if brand or model_name:
        compatibility = Q(compatible_brands="", compatible_models="")
        if brand:
            compatibility |= Q(compatible_brands__icontains=brand)
        if model_name:
            compatibility |= Q(compatible_models__icontains=model_name)
        rows = rows.filter(compatibility)
    results = [
        {
            "id": row.id,
            "text": row.name,
            "category": row.category or "قطعه",
            "sku": row.code or "",
            "brands": row.compatible_brands or "",
            "models": row.compatible_models or "",
        }
        for row in rows.order_by("sort_order", "name")[:30]
    ]
    return JsonResponse({"ok": True, "results": results})

__all__ = ['help_center', 'device_catalog_search', 'part_catalog_search']
