from __future__ import annotations

from functools import wraps
from dataclasses import dataclass
from typing import Iterable
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.cache import patch_vary_headers


def public_app_cors(view_func):
    """Allow only configured IranFixit app origins to read public JSON APIs."""
    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        if request.method == "OPTIONS":
            response = HttpResponse(status=204)
        else:
            response = view_func(request, *args, **kwargs)
        origin = (request.headers.get("Origin") or "").strip()
        if origin:
            parsed = urlsplit(origin)
            host = (parsed.hostname or "").lower().rstrip(".")
            allowed_hosts = {
                str(getattr(settings, "PUBLIC_DOMAIN", "") or "").lower().rstrip("."),
                *(str(value).lower().rstrip(".") for value in getattr(settings, "PUBLIC_DOMAIN_ALIASES", ())),
                *(str(value).lower().rstrip(".") for value in getattr(settings, "ROLE_PANEL_DOMAINS", {}).values()),
                *(str(value).lower().rstrip(".") for value in getattr(settings, "ROLE_PANEL_DOMAIN_MAP", {})),
            }
            allowed_hosts.discard("")
            if parsed.scheme in {"https", "http"} and host in allowed_hosts:
                response["Access-Control-Allow-Origin"] = origin
                response["Access-Control-Allow-Methods"] = "GET, OPTIONS"
                response["Access-Control-Allow-Headers"] = "Accept, X-Requested-With"
                response["Access-Control-Max-Age"] = "600"
                patch_vary_headers(response, ["Origin"])
        return response
    return wrapped


ROLE_ORDER = ["seller", "parts_seller", "courier", "warranty", "technician", "reception", "finance", "manager", "admin"]
ROLE_LABELS = {
    "admin": "مدیر کل",
    "manager": "مدیر",
    "finance": "مالی",
    "reception": "پذیرش",
    "technician": "تکنسین",
    "courier": "پیک",
    "warranty": "شرکت‌ها",
    "seller": "فروشنده قطعه مستقل",
    "parts_seller": "قطعه‌فروش تعمیرگاه",
    "none": "بدون دسترسی",
}

ROLE_GROUPS = {
    "admin": {"پنل: مدیر کل", "مدیر کل", "admin", "administrator", "owner"},
    "manager": {"پنل: مدیر", "مدیر", "manager"},
    "finance": {"پنل: مالی", "مالی", "حسابدار", "finance", "accountant"},
    "reception": {"پنل: پذیرش", "پذیرش", "اپراتور", "reception", "operator"},
    "technician": {"پنل: تکنسین", "تکنسین", "تعمیرکار", "technician"},
    "courier": {"پنل: پیک", "پیک", "courier"},
    "warranty": {"سامانه: شرکت‌ها", "پنل: شرکت‌ها", "شرکت‌ها", "سامانه: شرکت گارانتی", "پنل: شرکت گارانتی", "شرکت گارانتی", "warranty_company", "warranty"},
    "seller": {"پنل: فروشنده قطعه", "فروشنده قطعه", "فروشنده", "supplier", "seller", "vendor"},
    "parts_seller": {"پنل: قطعه‌فروش تعمیرگاه", "قطعه‌فروش", "parts_seller"},
}

CAPABILITIES = {
    "admin": {
        "dashboard", "repairs", "finance", "reports", "customers", "people", "technicians",
        "inventory", "warranty", "sms", "settings", "auction", "courier", "parts_market", "api_private",
    },
    "manager": {
        "dashboard", "repairs", "finance", "reports", "customers", "people", "technicians",
        "inventory", "warranty", "sms", "settings", "auction", "courier", "parts_market", "api_private",
    },
    "finance": {"dashboard", "finance", "reports", "customers", "sms", "api_private"},
    "reception": {"dashboard", "repairs", "customers", "warranty", "sms", "courier", "parts_market", "api_private"},
    # Marketplace offers expose supplier pricing and, after selection, contact
    # details. Technicians do repair work but do not manage commercial contact.
    "technician": {"dashboard", "repairs", "warranty", "inventory", "api_private"},
    "courier": {"dashboard", "courier"},
    "warranty": {"dashboard", "warranty", "inventory", "finance", "reports", "sms", "api_private"},
    "seller": {"dashboard", "parts_market", "finance", "reports", "inventory", "sms", "courier"},
    "parts_seller": {"dashboard", "inventory", "parts_market", "auction", "sms", "api_private"},
    "none": set(),
}

PUBLIC_EXACT_PATHS = {
    "/",
    "/signup/",
    "/register/",
    "/login/",
    "/logout/",
    "/forgot-password/",
    "/auth/captcha/",
    "/auth/otp/send/",
    "/auth/otp/verify/",
    "/repairs/map/reverse-geocode/",
    "/repairs/map/search/",
    "/repairs/devices/catalog-search/",
    "/repair-request/",
    "/auctions/",
}
PUBLIC_PREFIXES = (
    "/admin/login/",
    "/admin/logout/",
    "/admin/password",
    "/admin/jsi18n/",
    "/static/",
    "/media/",
    "/favicon.ico",
    "/payment/",
)
PUBLIC_REPAIR_PREFIXES = (
    "/repairs/customer/",  # public customer review link by repair code
)
PROTECTED_PREFIXES = (
    "/panel/",
    "/repairs/",
    "/billing/",
    "/api/customers/lookup/",
    "/api/customers/search/",
    "/api/devices/",
)


def _group_names(user) -> set[str]:
    if not getattr(user, "is_authenticated", False):
        return set()
    try:
        return set(user.groups.values_list("name", flat=True))
    except Exception:
        return set()


def _role_from_groups(names: Iterable[str]) -> str | None:
    names = set(names)
    for role in reversed(ROLE_ORDER):
        if names.intersection(ROLE_GROUPS.get(role, set())):
            return role
    return None



def _role_from_membership(user) -> str | None:
    try:
        from saas.models import Organization, OrganizationMembership
        membership = (
            OrganizationMembership.objects
            .filter(user=user, status="active", organization__status__in=["trial", "active"])
            .order_by("-is_primary", "id")
            .first()
        )
    except Exception:
        return None
    if not membership:
        try:
            if Organization.objects.filter(
                owner=user,
                organization_type=Organization.TYPE_WORKSHOP,
                status__in=["trial", "active"],
            ).exists():
                return "admin"
        except Exception:
            return None
        return None
    return {
        "owner": "admin",
        "admin": "admin",
        "manager": "manager",
        "secretary": "reception",
        "reception": "reception",
        "accountant": "finance",
        "technician": "technician",
        "parts_seller": "parts_seller",
        "courier": "courier",
    }.get(membership.role)

def _role_from_person_profile(user) -> str | None:
    email = (getattr(user, "email", "") or "").strip()
    if not email:
        return None
    try:
        from repairs.models import PersonProfile

        profile = PersonProfile.objects.filter(email__iexact=email, is_active=True).order_by("-updated_at").first()
    except Exception:
        return None
    if not profile:
        return None
    access = profile.access_level or "none"
    if access == "admin":
        return "admin"
    if access == "manager":
        return "manager"
    if access == "finance":
        return "finance"
    if profile.kind == "technician":
        return "technician"
    if profile.kind == "courier":
        return "courier"
    if access == "operator":
        return "reception"
    return None



def _role_from_part_seller(user) -> str | None:
    try:
        from repairs.models import PartSeller
        if PartSeller.objects.filter(user=user, is_active=True).exists():
            return "seller"
    except Exception:
        pass
    try:
        from saas.models import AccountProfile, Organization, OrganizationMembership
        profile = AccountProfile.objects.filter(user=user, public_role="supplier", status="active").first()
        if profile:
            return "seller"
        if Organization.objects.filter(
            owner=user,
            organization_type=Organization.TYPE_SUPPLIER,
            status__in=["pending", "trial", "active"],
        ).exists():
            return "seller"
        if OrganizationMembership.objects.filter(
            user=user,
            status="active",
            organization__organization_type=Organization.TYPE_SUPPLIER,
            organization__status__in=["pending", "trial", "active"],
        ).exists():
            return "seller"
    except Exception:
        return None
    return None


def _role_from_warranty_company(user) -> str | None:
    try:
        from saas.models import AccountProfile, Organization, OrganizationMembership
        profile = AccountProfile.objects.filter(user=user, public_role="warranty_company", status="active").first()
        if profile:
            return "warranty"
        if Organization.objects.filter(
            owner=user,
            organization_type=Organization.TYPE_WARRANTY,
            status__in=["pending", "trial", "active"],
        ).exists():
            return "warranty"
        if OrganizationMembership.objects.filter(
            user=user,
            status="active",
            organization__organization_type=Organization.TYPE_WARRANTY,
            organization__status__in=["pending", "trial", "active"],
        ).exists():
            return "warranty"
    except Exception:
        return None
    return None


def panel_role_for_user(user) -> str:
    if not getattr(user, "is_authenticated", False):
        return "none"
    if getattr(user, "is_superuser", False):
        return "admin"

    # Supplier accounts may own a SaaS supplier organization. That ownership
    # must never turn them into a workshop admin, otherwise they see پذیرش and
    # workshop-only menus. Resolve active PartSeller first.
    seller_role = _role_from_part_seller(user)
    try:
        profile = user.saas_profile
    except Exception:
        profile = None
    if seller_role and (profile is None or profile.status == "active" or getattr(profile, "public_role", "") == "supplier"):
        return seller_role
    # An active supplier profile is itself an authoritative platform identity.
    # If its PartSeller mirror was lost or tenant provisioning was partial, let
    # the supplier portal enter the seller flow; `_seller_profile_for_user()`
    # then recreates the missing seller mirror/workspace idempotently.
    if profile and profile.status == "active" and profile.public_role == "supplier":
        return "seller"

    warranty_role = _role_from_warranty_company(user)
    if warranty_role and (profile is None or profile.status == "active" or getattr(profile, "public_role", "") == "warranty_company"):
        return warranty_role

    membership_role = _role_from_membership(user)
    if membership_role:
        return membership_role

    # SaaS professional accounts need a real active workshop membership; loose
    # groups or matching email must not grant workshop access.
    if profile is not None:
        return "none"

    group_role = _role_from_groups(_group_names(user))
    if group_role:
        return group_role
    profile_role = _role_from_person_profile(user)
    if profile_role:
        return profile_role
    if getattr(user, "is_staff", False):
        return "manager"
    return "none"


def organization_access_allowed(user, organization_id) -> bool:
    """Return whether an authenticated user owns or actively belongs to an organization."""
    if not getattr(user, "is_authenticated", False) or not organization_id:
        return False
    try:
        from saas.models import Organization, OrganizationMembership
        organization = Organization.objects.filter(pk=organization_id).only("id", "owner_id").first()
        if not organization:
            return False
        if organization.owner_id == user.pk:
            return True
        return OrganizationMembership.objects.filter(
            organization_id=organization_id, user_id=user.pk, status="active"
        ).exists()
    except Exception:
        return False


def panel_capabilities_for_user(user) -> dict[str, bool]:
    # The sidebar, topbar, context processors and view authorization all ask
    # for the same capability map during one request. AuthenticationMiddleware
    # creates one user instance per request, so an attribute cache avoids
    # repeatedly resolving membership, subscription and module rows without
    # introducing cross-request staleness.
    try:
        from saas.context import get_current_organization_id
        capability_cache_key = int(get_current_organization_id() or 0)
    except Exception:
        capability_cache_key = 0
    cached_capabilities = getattr(user, "_iranfixit_panel_capabilities", {}).get(capability_cache_key)
    if cached_capabilities is not None:
        return dict(cached_capabilities)

    role = panel_role_for_user(user)
    caps = set(CAPABILITIES.get(role, set()))
    has_saas_identity = False
    if getattr(user, "is_authenticated", False) and not getattr(user, "is_superuser", False):
        try:
            has_saas_identity = bool(getattr(user, "saas_profile", None)) or user.organization_memberships.exists() or bool(_role_from_part_seller(user))
        except Exception:
            has_saas_identity = False
    if has_saas_identity:
        try:
            from saas.context import get_current_organization_id
            from saas.models import Organization
            from saas.services import active_module_codes_for, business_organization_for_user
            org_id = get_current_organization_id()
            organization = Organization.objects.filter(pk=org_id).first() if org_id else None
            if role == "seller":
                supplier_org = business_organization_for_user(user, Organization.TYPE_SUPPLIER, create_if_missing=False)
                if supplier_org:
                    organization = supplier_org
            elif role == "warranty":
                warranty_org = business_organization_for_user(user, Organization.TYPE_WARRANTY, create_if_missing=True)
                if warranty_org:
                    organization = warranty_org
            else:
                user_org = business_organization_for_user(user, Organization.TYPE_WORKSHOP, create_if_missing=False)
                if organization is None:
                    organization = user_org
                elif user_org and organization.pk != user_org.pk:
                    belongs_to_current = (
                        organization.owner_id == user.id
                        or organization.memberships.filter(user=user, status="active").exists()
                    )
                    if not belongs_to_current:
                        organization = user_org
            module_codes = active_module_codes_for(organization) if organization else set()
        except Exception:
            module_codes = set()
        module_required = {
            "finance": "accounting",
            "reports": "analytics",
            "inventory": "inventory",
            "warranty": "warranty",
            "sms": "sms",
            "auction": "auctions",
            "courier": "courier",
        }
        if role != "seller":
            module_required["parts_market"] = "parts-market"
        for capability, module_code in module_required.items():
            if capability in caps and module_code not in module_codes:
                caps.remove(capability)
    if getattr(user, "is_authenticated", False) and getattr(user, "is_superuser", False):
        caps.add("migration")
    else:
        caps.discard("migration")
    keys = {
        "dashboard", "repairs", "finance", "reports", "customers", "people", "technicians",
        "inventory", "warranty", "sms", "settings", "auction", "courier", "parts_market", "migration", "api_private",
    }
    result = {key: key in caps for key in keys} | {"role": role, "role_label": ROLE_LABELS.get(role, role)}
    request_cache = getattr(user, "_iranfixit_panel_capabilities", {})
    request_cache[capability_cache_key] = dict(result)
    user._iranfixit_panel_capabilities = request_cache
    return result


def _is_public_path(path: str) -> bool:
    if path in PUBLIC_EXACT_PATHS:
        return True
    if any(path.startswith(prefix) for prefix in PUBLIC_PREFIXES):
        return True
    if any(path.startswith(prefix) for prefix in PUBLIC_REPAIR_PREFIXES):
        return True
    # Public IMEI helper is allowed for the online form, but the view itself hides private active-repair data.
    if path.startswith("/api/imei/analyze/"):
        return True
    return False


def _required_capability(path: str) -> str:
    if path.startswith("/panel/"):
        return "dashboard"
    if path.startswith("/billing/"):
        return "finance"
    if path.startswith("/api/customers/") or path.startswith("/api/devices/"):
        return "api_private"
    if path.startswith("/repairs/help"):
        return "dashboard"
    if path.startswith("/repairs/migration"):
        return "migration"
    if path.startswith("/repairs/reports"):
        return "reports"
    if path.startswith("/repairs/customers/debtors"):
        return "finance"
    if path.startswith("/repairs/customers"):
        return "customers"
    if path.startswith("/repairs/people"):
        return "people"
    if path.startswith("/repairs/technicians"):
        return "technicians"
    if path.startswith("/repairs/supplier-store"):
        return "parts_market"
    if path.startswith("/repairs/parts-market"):
        return "parts_market"
    if path.startswith("/repairs/inventory"):
        return "inventory"
    if path.startswith("/repairs/warranties"):
        return "warranty"
    if path.startswith("/repairs/notifications"):
        return "sms"
    if path.startswith("/repairs/workshop") or path.startswith("/repairs/settings"):
        return "settings"
    if path.startswith("/repairs/auction"):
        return "auction"
    if "dispatch-courier" in path:
        return "courier"
    if path.startswith("/repairs/"):
        return "repairs"
    return "dashboard"


def path_is_protected(path: str) -> bool:
    if _is_public_path(path):
        return False
    return any(path.startswith(prefix) for prefix in PROTECTED_PREFIXES)


class PanelSecurityMiddleware:
    """Require login and a practical panel role for every private panel endpoint."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info or "/"
        if path_is_protected(path):
            if not getattr(request, "user", AnonymousUser()).is_authenticated:
                login_url = getattr(settings, "LOGIN_URL", "/admin/login/")
                return redirect(f"{login_url}?next={request.get_full_path()}")
            required = _required_capability(path)
            caps = panel_capabilities_for_user(request.user)
            if not caps.get(required, False):
                return HttpResponseForbidden(
                    "دسترسی شما برای این بخش کافی نیست. از مدیر سیستم بخواهید نقش مناسب را برای حساب کاربری شما تنظیم کند."
                )
        return self.get_response(request)


def panel_security_context(request):
    user = getattr(request, "user", None)
    support_org = getattr(request, "organization", None)
    if (
        user
        and getattr(user, "is_authenticated", False)
        and getattr(user, "is_superuser", False)
        and getattr(support_org, "organization_type", "") == "supplier"
    ):
        caps = {key: key in CAPABILITIES["seller"] for key in {
            "dashboard", "repairs", "finance", "reports", "customers", "people", "technicians",
            "inventory", "warranty", "sms", "settings", "auction", "courier", "parts_market", "api_private",
        }} | {"role": "seller", "role_label": ROLE_LABELS["seller"]}
    else:
        caps = panel_capabilities_for_user(user) if user and getattr(user, "is_authenticated", False) else panel_capabilities_for_user(AnonymousUser())
    return {
        "panel_perms": caps,
        "panel_role": caps.get("role", "none"),
        "panel_role_label": caps.get("role_label", "بدون دسترسی"),
    }
