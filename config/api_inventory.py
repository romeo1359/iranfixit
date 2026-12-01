"""Inventory availability alerts for workshop and technician clients."""
from __future__ import annotations

from django.db.models import F, Q

from config.api_common import api_view, page_number, require_capability, require_organization, response, scalar
from repairs.models import InventoryPart


def _serialize_part(item):
    return {
        "id": item.pk,
        "name": item.name,
        "sku": item.sku,
        "category": item.category_title,
        "brand": item.compatible_brands,
        "model": item.compatible_models,
        "color": item.display_color,
        "quantity": scalar(item.quantity),
        "minimum_stock": scalar(item.min_stock),
        "available": bool(item.is_active and item.quantity > 0),
        "needs_reorder": item.needs_reorder,
        "location": item.location,
        "updated_at": scalar(item.updated_at),
    }


@api_view(["GET"])
def inventory_alerts(request):
    organization = require_organization(request, organization_type="workshop")
    require_capability(request, "inventory", roles=("technician",))
    queryset = InventoryPart.all_objects.filter(organization_id=organization.pk, is_active=True).select_related("master_item", "legacy_category")
    state = str(request.GET.get("state") or "low").strip()
    if state == "low":
        queryset = queryset.filter(quantity__lte=F("min_stock"))
    elif state == "available":
        queryset = queryset.filter(quantity__gt=0)
    elif state == "out":
        queryset = queryset.filter(quantity=0)
    elif state != "all":
        from config.api_common import ApiError
        raise ApiError("state_invalid", "فیلتر موجودی معتبر نیست.", 400)
    query = str(request.GET.get("q") or "").strip()
    if query:
        queryset = queryset.filter(Q(legacy_name__icontains=query) | Q(master_item__name__icontains=query) | Q(legacy_sku__icontains=query))
    queryset = queryset.order_by("quantity", "legacy_name", "master_item__name")
    items, meta = page_number(request, queryset, _serialize_part)
    meta["workspace_id"] = organization.pk
    meta["state"] = state
    return response(items, meta=meta)
