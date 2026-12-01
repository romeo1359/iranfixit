"""Canonical address synchronization for tenant person identities.

A phone number is the identity merge key used by the migration rules.  Within a
single tenant the same physical person can appear as Customer, PersonProfile and
Technician; these rows must never drift to different city/address/coordinates.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db.models import Q

from customers.models import Customer
from technicians.models import Technician

from .geography import canonical_iran_location
from .models import PartSeller, PersonProfile, WorkshopProfile


def _coord(value, *, latitude=False):
    if value in (None, ""):
        return None
    try:
        parsed = Decimal(str(value).strip().replace("٫", "."))
    except (InvalidOperation, ValueError):
        raise ValidationError("مختصات واردشده معتبر نیست.")
    low, high = ((Decimal("24"), Decimal("41")) if latitude else (Decimal("43"), Decimal("64")))
    if parsed < low or parsed > high:
        raise ValidationError("مختصات باید داخل محدوده جغرافیایی ایران باشد.")
    return parsed.quantize(Decimal("0.0000001"))


def canonical_person_location(*, province="", city="", address="", latitude=None, longitude=None):
    raw_province = str(province or "").strip()
    raw_city = str(city or "").strip()
    canonical_province, canonical_city = canonical_iran_location(raw_province, raw_city)
    if raw_city and not canonical_city:
        raise ValidationError("شهر انتخاب‌شده با استان مطابقت ندارد.")
    if raw_province and not canonical_province:
        raise ValidationError("استان انتخاب‌شده معتبر نیست.")
    lat = _coord(latitude, latitude=True)
    lng = _coord(longitude, latitude=False)
    if (lat is None) != (lng is None):
        raise ValidationError("عرض و طول جغرافیایی باید با هم ثبت شوند.")
    return {
        "province": canonical_province,
        "city": canonical_city,
        "address": str(address or "").strip(),
        "latitude": lat,
        "longitude": lng,
    }


def sync_person_location(phone, location, *, organization_id=None):
    """Apply one canonical location to every representation of the same person.

    Tenant-owned rows are scoped by organization. Shared SaaS profile/workspace
    rows are touched only when they belong to that same organization, avoiding
    accidental cross-workshop updates for a reused phone number.
    """
    phone = str(phone or "").strip()
    if not phone:
        return {"customer": 0, "person": 0, "technician": 0, "seller": 0, "account_profile": 0, "organization": 0, "workshop": 0}
    payload = {key: location.get(key) for key in ("province", "city", "address", "latitude", "longitude")}
    customer_qs = Customer.objects.filter(phone=phone)
    person_qs = PersonProfile.objects.filter(phone=phone)
    technician_qs = Technician.objects.filter(phone=phone)
    seller_qs = PartSeller.objects.filter(phone=phone)
    workshop_qs = WorkshopProfile.objects.filter()
    if organization_id:
        customer_qs = customer_qs.filter(organization_id=organization_id)
        person_qs = person_qs.filter(organization_id=organization_id)
        technician_qs = technician_qs.filter(organization_id=organization_id)
        seller_qs = seller_qs.filter(organization_id=organization_id)
        workshop_qs = workshop_qs.filter(organization_id=organization_id).filter(
            Q(mobile=phone) | Q(phone=phone)
        )
    else:
        workshop_qs = workshop_qs.none()

    customer_payload = {**payload, "map_address": payload["address"]}
    workshop_payload = {
        "province": payload["province"], "city": payload["city"],
        "address": payload["address"], "address_from_map": payload["address"],
        "map_lat": payload["latitude"], "map_lng": payload["longitude"],
    }
    result = {
        "customer": customer_qs.update(**customer_payload),
        "person": person_qs.update(**payload),
        "technician": technician_qs.update(**payload),
        "seller": seller_qs.update(**payload),
        "workshop": workshop_qs.update(**workshop_payload),
        "account_profile": 0,
        "organization": 0,
    }

    if organization_id:
        # Shared SaaS identities live in the public schema. Tenant requests may
        # currently be executing with a workshop search_path, so switch back
        # explicitly before touching those tables.
        from saas.models import AccountProfile, Organization
        from saas.services import public_schema_context

        with public_schema_context():
            result["organization"] = Organization.objects.filter(
                pk=organization_id, phone=phone
            ).update(**payload)
            profile_ids = list(
                AccountProfile.objects.filter(phone=phone)
                .filter(
                    Q(user__organization_memberships__organization_id=organization_id)
                    | Q(user__owned_saas_organizations__id=organization_id)
                )
                .values_list("pk", flat=True)
                .distinct()
            )
            if profile_ids:
                result["account_profile"] = AccountProfile.objects.filter(pk__in=profile_ids).update(**payload)
    return result


def best_existing_location(rows):
    """Pick the most complete real location; never invent missing geography."""
    rows = list(rows)
    if not rows:
        return None
    def score(row):
        return sum([
            bool(getattr(row, "province", "")), bool(getattr(row, "city", "")),
            bool(getattr(row, "address", "")), getattr(row, "latitude", None) is not None,
            getattr(row, "longitude", None) is not None,
        ])
    source = max(rows, key=score)
    return {
        "province": getattr(source, "province", "") or "",
        "city": getattr(source, "city", "") or "",
        "address": getattr(source, "address", "") or "",
        "latitude": getattr(source, "latitude", None),
        "longitude": getattr(source, "longitude", None),
    }
