from __future__ import annotations

import hashlib
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache

IRAN_BOUNDS = {"min_lat": 24.0, "max_lat": 41.0, "min_lng": 43.0, "max_lng": 64.0}


def _clean_location(value: object) -> str:
    text = str(value or "").strip()
    text = re.sub(r"^(استان|شهرستان|شهر|بخش|دهستان|منطقه)\s+", "", text)
    return text.strip(" _،-")


def _user_agent() -> str:
    domain = getattr(settings, "PUBLIC_DOMAIN", "") or "localhost"
    return f"IranFixit/{getattr(settings, 'APP_VERSION', 'dev')} (support@{domain})"


def _request(path: str, params: dict, *, cache_seconds: int) -> dict | list:
    query = urlencode(params)
    cache_key = "iranfixit:geo:" + hashlib.sha256(f"{path}?{query}".encode()).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    request = Request(
        f"https://nominatim.openstreetmap.org/{path}?{query}",
        headers={"User-Agent": _user_agent(), "Accept": "application/json"},
    )
    try:
        with urlopen(request, timeout=7) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except (URLError, HTTPError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError("geocoding-unavailable") from exc
    cache.set(cache_key, payload, cache_seconds)
    return payload


def _components(address: dict) -> dict:
    province = _clean_location(address.get("province") or address.get("state") or address.get("region"))
    city = _clean_location(
        address.get("city") or address.get("town") or address.get("municipality")
        or address.get("village") or address.get("county")
    )
    county = _clean_location(address.get("county") or city)
    district = _clean_location(
        address.get("city_district") or address.get("borough") or address.get("suburb")
        or address.get("quarter") or address.get("neighbourhood")
    )
    street = _clean_location(address.get("road") or address.get("pedestrian") or address.get("residential") or address.get("street"))
    alley = _clean_location(address.get("alley") or address.get("path") or address.get("footway"))
    house_number = _clean_location(address.get("house_number"))
    postcode = _clean_location(address.get("postcode"))
    return {
        "province": province, "county": county, "city": city, "region": district,
        "street": street, "alley": alley, "house_number": house_number, "postcode": postcode,
    }


def _compact(payload: dict) -> str:
    components = _components(payload.get("address") or {})
    parts = []
    # Neighbourhood names between city and street make the address noisy.
    region = components["region"] if not (components["street"] or components["alley"]) else ""
    for value in [components["province"], components["city"], region, components["street"], components["alley"]]:
        if value and value not in parts:
            parts.append(value)
    if components["house_number"]:
        parts.append(f"پلاک {components['house_number']}")
    compact = "، ".join(parts)
    raw = _clean_location(payload.get("display_name"))
    # Nominatim often returns richer information for metropolitan districts in display_name.
    if len(compact) < 12 and raw:
        return raw
    return compact or raw

def reverse_geocode(lat: float, lng: float) -> dict:
    if not (IRAN_BOUNDS["min_lat"] <= lat <= IRAN_BOUNDS["max_lat"] and IRAN_BOUNDS["min_lng"] <= lng <= IRAN_BOUNDS["max_lng"]):
        raise ValueError("outside-iran")
    payload = _request(
        "reverse",
        {
            "format": "jsonv2",
            "lat": f"{lat:.7f}",
            "lon": f"{lng:.7f}",
            "accept-language": "fa",
            "addressdetails": 1,
            "zoom": 18,
            "namedetails": 1,
        },
        cache_seconds=60 * 60 * 24 * 14,
    )
    if not isinstance(payload, dict):
        raise RuntimeError("invalid-geocoding-response")
    compact = _compact(payload)
    return {
        "address": compact,
        "display_name": compact,
        "full_address": str(payload.get("display_name") or compact),
        "components": _components(payload.get("address") or {}),
        "coordinates": f"{lat:.7f},{lng:.7f}",
        "lat": round(lat, 7),
        "lng": round(lng, 7),
    }


def forward_geocode(query: str, *, limit: int = 5) -> list[dict]:
    query = str(query or "").strip()
    if len(query) < 2:
        return []
    payload = _request(
        "search",
        {
            "format": "jsonv2",
            "q": query,
            "accept-language": "fa",
            "addressdetails": 1,
            "countrycodes": "ir",
            "limit": max(1, min(limit, 10)),
        },
        cache_seconds=60 * 60 * 24 * 7,
    )
    rows = []
    for item in payload if isinstance(payload, list) else []:
        try:
            lat = float(item.get("lat"))
            lng = float(item.get("lon"))
        except (TypeError, ValueError):
            continue
        if not (IRAN_BOUNDS["min_lat"] <= lat <= IRAN_BOUNDS["max_lat"] and IRAN_BOUNDS["min_lng"] <= lng <= IRAN_BOUNDS["max_lng"]):
            continue
        compact = _compact(item)
        rows.append(
            {
                "lat": round(lat, 7),
                "lng": round(lng, 7),
                "address": compact,
                "display_name": compact,
                "full_address": str(item.get("display_name") or compact),
                "components": _components(item.get("address") or {}),
            }
        )
    return rows
