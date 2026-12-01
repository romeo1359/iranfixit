from __future__ import annotations

import sqlite3
from collections import OrderedDict
from pathlib import Path

from django.conf import settings
from django.db.models import Q

from devices.models import TacDeviceIdentity
from saas.models import PlatformCatalogItem
from saas.analytics.catalog import match_active_device_type

_INVALID_VALUES = {"", "N/A", "NA", "UNKNOWN", "NONE", "NOT AVAILABLE", "-"}


def _clean(value: object) -> str:
    text = str(value or "").strip()
    return "" if text.upper() in _INVALID_VALUES else text


def _catalog_path() -> Path:
    default = Path(__file__).resolve().parent / "data" / "tac_catalog.db"
    return Path(getattr(settings, "IMEI_TAC_SQLITE_FILE", "") or default)


def _sqlite_rows(sql: str, params: tuple = ()) -> list[tuple]:
    path = _catalog_path()
    if not path.exists():
        return []
    try:
        uri = f"file:{path.as_posix()}?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=2) as conn:
            conn.execute("PRAGMA query_only = ON")
            return list(conn.execute(sql, params).fetchall())
    except (sqlite3.Error, OSError):
        return []


def brand_options(query: str = "", limit: int = 60, *, master_only: bool = False, device_type: str = "") -> list[dict]:
    query = _clean(query)
    items: OrderedDict[str, dict] = OrderedDict()

    # Brands are platform-managed choices, independent from model type. Keep
    # every active brand visible in intake (including newly-added brands); the
    # model endpoint applies the selected device-type restriction separately.
    shared = PlatformCatalogItem.objects.filter(item_type="device_brand", is_active=True)
    if query:
        shared = shared.filter(name__icontains=query)
    for row in (shared[:limit] if isinstance(shared, list) else shared.order_by("sort_order", "name")[:limit]):
        key = row.name.casefold()
        items[key] = {"id": f"master-{row.pk}", "text": row.name, "brand": row.name, "source": "master"}

    if master_only:
        return list(items.values())[:limit]

    params: tuple = ()
    where = "WHERE brand NOT IN ('', 'N/A', 'UNKNOWN')"
    if query:
        where += " AND brand LIKE ? COLLATE NOCASE"
        params = (f"%{query}%",)
    rows = _sqlite_rows(
        f"SELECT brand, COUNT(*) AS total FROM tac_device {where} GROUP BY brand ORDER BY total DESC, brand LIMIT ?",
        (*params, max(limit * 2, 100)),
    )
    for brand, _count in rows:
        brand = _clean(brand)
        if not brand:
            continue
        display = brand.title() if brand.isupper() else brand
        items.setdefault(display.casefold(), {"id": f"bundled-{display}", "text": display, "brand": display, "source": "bundled_tac"})
        if len(items) >= limit:
            break
    return list(items.values())[:limit]


def model_options(brand: str, query: str = "", limit: int = 100, *, master_only: bool = False, device_type: str = "") -> list[dict]:
    brand = _clean(brand)
    query = _clean(query)
    items: OrderedDict[str, dict] = OrderedDict()

    shared = PlatformCatalogItem.objects.filter(item_type="device_model", is_active=True)
    if brand:
        shared = shared.filter(parent_name__iexact=brand)
    if query:
        shared = shared.filter(Q(name__icontains=query) | Q(factory_model_name__icontains=query))
    shared_rows = list(shared.order_by("sort_order", "name")[: max(limit * 4, 200)])
    active_types = list(PlatformCatalogItem.objects.filter(item_type="device_type", is_active=True).values_list("name", flat=True))
    if device_type:
        canonical_type = match_active_device_type(device_type, active_types)
        shared_rows = [row for row in shared_rows if canonical_type and match_active_device_type(row.category, active_types) == canonical_type]
    for row in shared_rows[:limit]:
        model = _clean(row.name)
        if not model:
            continue
        key = f"{brand.casefold()}::{model.casefold()}"
        items[key] = {
            "id": f"master-{row.pk}",
            "text": model,
            "brand": row.parent_name or brand,
            "model": model,
            "technical_model": row.factory_model_name or model,
            "marketing_name": model,
            "canonical_model_uuid": str(row.canonical_id),
            "canonical_model_key": row.canonical_key or "",
            "device_type": match_active_device_type(row.category, active_types) if row.category else "",
            "image": row.image_src or "",
            "source": "master",
            "trusted": True,
        }

    if master_only:
        return list(items.values())[:limit]

    where = ["model NOT IN ('', 'N/A', 'UNKNOWN')"]
    params: list[str] = []
    if brand:
        where.append("brand = ? COLLATE NOCASE")
        params.append(brand)
    if query:
        where.append("model LIKE ? COLLATE NOCASE")
        params.append(f"%{query}%")
    rows = _sqlite_rows(
        "SELECT brand, model, COUNT(*) AS total FROM tac_device WHERE "
        + " AND ".join(where)
        + " GROUP BY brand, model ORDER BY total DESC, model LIMIT ?",
        (*params, max(limit * 2, 160)),
    )
    for row_brand, model, _count in rows:
        row_brand = _clean(row_brand)
        model = _clean(model)
        if not model:
            continue
        display_brand = row_brand.title() if row_brand.isupper() else row_brand
        key = f"{display_brand.casefold()}::{model.casefold()}"
        items.setdefault(
            key,
            {
                "id": f"bundled-{display_brand}-{model}",
                "text": model,
                "brand": display_brand,
                "model": model,
                "technical_model": model,
                "marketing_name": model,
                "image": "",
                "source": "bundled_tac",
                "trusted": True,
            },
        )
        if len(items) >= limit:
            break
    return list(items.values())[:limit]


def search_devices(query: str = "", brand: str = "", limit: int = 40) -> list[dict]:
    query = _clean(query)
    brand = _clean(brand)
    items: OrderedDict[str, dict] = OrderedDict()

    for item in model_options(brand=brand, query=query, limit=limit):
        key = f"{item.get('brand', '').casefold()}::{item.get('technical_model', item.get('model', '')).casefold()}"
        items[key] = item

    try:
        tenant_rows = TacDeviceIdentity.objects.filter(source__in=["external", "catalog", "manual"]).exclude(brand="")
        if brand:
            tenant_rows = tenant_rows.filter(brand__iexact=brand)
        if query:
            tenant_rows = tenant_rows.filter(
                Q(tac__icontains="".join(ch for ch in query if ch.isdigit())[:8])
                | Q(brand__icontains=query)
                | Q(technical_model__icontains=query)
                | Q(marketing_name__icontains=query)
            )
        for row in tenant_rows.order_by("sort_order", "brand", "marketing_name", "technical_model")[:limit]:
            model = _clean(row.marketing_name or row.technical_model)
            technical = _clean(row.technical_model or model)
            if not model and not technical:
                continue
            key = f"{row.brand.casefold()}::{technical.casefold()}"
            items[key] = {
                "id": f"tenant-{row.pk}",
                "text": " ".join(part for part in [row.brand, model or technical] if part),
                "brand": row.brand,
                "model": model or technical,
                "technical_model": technical,
                "marketing_name": model,
                "tac": row.tac,
                "image": row.image.url if row.image else "",
                "source": row.source,
                "trusted": True,
            }
    except Exception:
        # Public schema and partially migrated tenants can still use the shared
        # master catalog and the bundled read-only TAC repository.
        pass
    return list(items.values())[:limit]
