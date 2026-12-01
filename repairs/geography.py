"""Canonical Iran province/city choices shared by every panel.

The geography tables belong to tenant apps.  Platform-admin requests can run
on the public schema (which intentionally has no repairs tables), while older
workspaces may contain numeric province/city IDs in CharFields.  This module
always materializes a safe catalogue and translates those legacy IDs to the
human-readable names used by forms and reports.
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from functools import lru_cache

from django.conf import settings
from django.db import connection

from .models import IranCity, IranProvince


@dataclass(frozen=True)
class ProvinceOption:
    id: int
    name: str


@dataclass(frozen=True)
class CityOption:
    id: int
    province_id: int
    province_name: str
    name: str


_DIGIT_TRANSLATION = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _clean(value):
    return " ".join(str(value or "").translate(_DIGIT_TRANSLATION).strip().split())


def _catalog_in_current_schema():
    table_names = set(connection.introspection.table_names())
    if "repairs_iranprovince" not in table_names or "repairs_irancity" not in table_names:
        return [], []
    provinces = [
        ProvinceOption(id=row["id"], name=row["name"])
        for row in IranProvince.objects.order_by("sort_order", "name").values("id", "name")
    ]
    cities = [
        CityOption(
            id=row["id"],
            province_id=row["province_id"],
            province_name=row["province__name"],
            name=row["name"],
        )
        for row in IranCity.objects.select_related("province")
        .order_by("province__sort_order", "name")
        .values("id", "province_id", "province__name", "name")
    ]
    return provinces, cities


@lru_cache(maxsize=1)
def iran_location_catalog():
    """Return plain, schema-independent province and city values.

    Prefer the active tenant catalogue. If the request is on ``public`` or an
    incomplete legacy schema, fall back to the default operational tenant.
    """

    provinces, cities = _catalog_in_current_schema()
    if provinces and cities:
        return tuple(provinces), tuple(cities)
    if not getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        return tuple(provinces), tuple(cities)

    # Imports stay local to keep repairs/saas model loading acyclic.
    from saas.models import Organization
    from saas.services import public_schema_context, tenant_schema_context

    with public_schema_context():
        reference_schema = (
            Organization.objects.filter(is_default=True)
            .exclude(schema_name="")
            .values_list("schema_name", flat=True)
            .first()
            or ""
        )
    context = tenant_schema_context(reference_schema) if reference_schema else nullcontext()
    with context:
        fallback_provinces, fallback_cities = _catalog_in_current_schema()
        return tuple(fallback_provinces), tuple(fallback_cities)


def province_city_choices():
    provinces, cities = iran_location_catalog()
    city_map = {province.name: [] for province in provinces}
    for city in cities:
        city_map.setdefault(city.province_name, []).append(city.name)
    return provinces, city_map


def canonical_iran_location(province_value, city_value):
    """Resolve stored IDs or submitted names to canonical Persian names.

    A province can be returned without a city so forms can preserve a valid
    partial selection. A mismatched province/city pair never passes silently.
    """

    provinces, cities = iran_location_catalog()
    raw_province = _clean(province_value)
    raw_city = _clean(city_value)
    province_by_id = {str(item.id): item for item in provinces}
    province_by_name = {_clean(item.name).casefold(): item for item in provinces}
    city_by_id = {str(item.id): item for item in cities}

    province = province_by_id.get(raw_province) or province_by_name.get(raw_province.casefold())
    matching_cities = [item for item in cities if province and item.province_id == province.id]
    city = city_by_id.get(raw_city)
    if city is None and raw_city:
        candidates = [item for item in (matching_cities or cities) if _clean(item.name).casefold() == raw_city.casefold()]
        if len(candidates) == 1:
            city = candidates[0]

    if province and city and city.province_id != province.id:
        return province.name, ""
    if not province and city:
        province = province_by_id.get(str(city.province_id))
    return (province.name if province else "", city.name if province and city else "")


def valid_iran_location(province_value, city_value):
    province, city = canonical_iran_location(province_value, city_value)
    return bool(province and city)
