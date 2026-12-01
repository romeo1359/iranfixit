from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from repairs.models import SmsProviderSetting

from .models import AccountProfile, Organization, OrganizationMembership, PlatformAdvertisement, PlatformBrandingSetting, PlatformDashboardSnapshot, SaasPurchaseInvoice, SupportTicket
from .advertising import rotate_ad_sequence
from .services import business_organization_for_user, subscription_state_for


def _cache_get(key, default=None):
    try:
        return cache.get(key, default)
    except Exception:
        return default


def _cache_set(key, value, timeout):
    try:
        cache.set(key, value, timeout)
    except Exception:
        pass


def saas_context(request):
    public_site_url = (getattr(settings, "PUBLIC_SITE_URL", "") or "").rstrip("/")
    public_account_defaults = {
        "public_imei_analyze_url": f"{public_site_url}/api/imei/analyze/" if public_site_url else "/api/imei/analyze/",
        "public_device_catalog_url": f"{public_site_url}/repairs/devices/catalog-search/" if public_site_url else "/repairs/devices/catalog-search/",
    }
    if getattr(request, "_skip_saas_context", False):
        # Keep 404/500 templates independent of a failed or closed DB connection.
        return {
            "platform_branding": None,
            "app_version": getattr(settings, "APP_VERSION", ""),
            "is_platform_superadmin": False,
            "public_account_url": "/account/",
            **public_account_defaults,
        }
    user = getattr(request, "user", None)
    public_account_url = "/login/"
    path = getattr(request, "path_info", "") or ""
    has_public_header = (
        path == "/"
        or path.startswith((
            "/repair-request/", "/repair-estimate/", "/theft-report/", "/auctions/",
            "/workshops/", "/technicians/", "/blog/", "/r/", "/er/",
        ))
    )
    if user and getattr(user, "is_authenticated", False) and has_public_header:
        try:
            from .services import role_home_url
            public_account_url = role_home_url(user)
        except Exception:
            public_account_url = "/account/"
    if path == "/saas-admin/login/" and not getattr(user, "is_authenticated", False):
        # The credential page is deliberately standalone.  In particular it
        # must not run get_or_create() for branding while PostgreSQL is under
        # I/O pressure; the template only needs the versioned favicon URL.
        return {
            "platform_branding": None,
            "app_version": getattr(settings, "APP_VERSION", ""),
            "is_platform_superadmin": False,
            "public_account_url": public_account_url,
            **public_account_defaults,
        }
    profile = getattr(user, "saas_profile", None) if user and getattr(user, "is_authenticated", False) else None
    membership = None
    if user and getattr(user, "is_authenticated", False) and getattr(request, "organization", None):
        membership = OrganizationMembership.objects.filter(user=user, organization=request.organization, status="active").first()
    is_platform_superadmin = bool(user and getattr(user, "is_superuser", False))
    organization = getattr(request, "organization", None)
    if (
        user
        and getattr(user, "is_authenticated", False)
        and not getattr(user, "is_superuser", False)
        and getattr(profile, "public_role", "") == "supplier"
        and getattr(organization, "organization_type", None) != Organization.TYPE_SUPPLIER
    ):
        supplier_org = business_organization_for_user(user, Organization.TYPE_SUPPLIER, create_if_missing=False)
        if supplier_org:
            organization = supplier_org
            request.organization = supplier_org
    subscription_cache = getattr(request, "_iranfixit_subscription_states", {})
    subscription_key = int(getattr(organization, "pk", 0) or 0) if organization else 0
    current_subscription_state = subscription_cache.get(subscription_key) if organization else None
    if organization and current_subscription_state is None:
        current_subscription_state = subscription_state_for(organization)
        subscription_cache[subscription_key] = current_subscription_state
        request._iranfixit_subscription_states = subscription_cache
    owner = getattr(organization, "owner", None) if organization else None
    if owner is None and user and getattr(user, "is_authenticated", False):
        # Public-role panels (supplier/courier/technician) are owned by the
        # account that completed registration, even when no tenant is selected.
        owner = user
    panel_owner_name = ""
    if owner:
        panel_owner_name = owner.get_full_name() or getattr(owner, "username", "")
    if not panel_owner_name and profile:
        panel_owner_name = profile.full_name
    dashboard_ad = None
    dashboard_ads = []
    if organization and user and getattr(user, "is_authenticated", False):
        now = timezone.now()
        path = getattr(request, "path_info", "") or ""
        is_supplier_panel = (
            path.startswith("/supplier/")
            or getattr(profile, "public_role", "") == "supplier"
            or getattr(organization, "organization_type", None) == Organization.TYPE_SUPPLIER
        )
        page_key = "all"
        if path == "/panel/" or path.startswith("/supplier/dashboard") or path.startswith("/technician/dashboard"):
            page_key = "dashboard"
        elif path.startswith("/repairs/create/"):
            page_key = "reception"
        elif path.startswith("/repairs/parts-market/") or path.endswith("/parts-invoice/") or path.endswith("/waiting-part/"):
            page_key = "parts"
        elif path.startswith("/workshop/catalog/"):
            page_key = "catalog"
        ad_target = "supplier" if is_supplier_panel else "workshop"
        dashboard_ads = list(
            PlatformAdvertisement.objects.filter(is_active=True, starts_at__lte=now)
            .filter(Q(ends_at__isnull=True) | Q(ends_at__gte=now))
            .filter(target__in=[ad_target, "all"])
            .filter(Q(display_page=page_key) | Q(display_page="all"))
            .order_by("-priority", "-created_at")[:8]
        )
        dashboard_ads = rotate_ad_sequence(request, dashboard_ads, f"{ad_target}:{page_key}")
        # The supplier market renders ads inside the request stream itself.
        if is_supplier_panel and page_key == "parts" and path.startswith("/repairs/parts-market/"):
            dashboard_ads = []
        dashboard_ad = dashboard_ads[0] if dashboard_ads else None
    panel_type = ""
    if path.startswith("/saas-admin/"):
        panel_type = "سوپرادمین"
    elif organization:
        org_type = organization.get_organization_type_display()
        plan_name = current_subscription_state["plan_name"] if current_subscription_state else "بدون اشتراک"
        panel_type = f"{org_type} | {plan_name}"
    elif profile:
        panel_type = profile.get_public_role_display()

    platform_sms_balance = None
    support_ticket_badge = 0
    if user and getattr(user, "is_authenticated", False) and not getattr(user, "is_superuser", False):
        try:
            support_ticket_badge = SupportTicket.objects.filter(
                created_by=user,
                status=SupportTicket.STATUS_PENDING_USER,
            ).count()
        except Exception:
            support_ticket_badge = 0
    if is_platform_superadmin and path.startswith("/saas-admin/"):
        cache_key = "iranfixit:platform_sms_balance:v1"
        platform_sms_balance = _cache_get(cache_key)
        if platform_sms_balance is None:
            try:
                provider = SmsProviderSetting.current()
                platform_sms_balance = {
                    "balance": provider.last_credit_balance,
                    "unit": provider.last_credit_unit or "unknown",
                    "provider": provider.get_provider_display(),
                    "ok": not bool(provider.last_error),
                    "error": provider.last_error,
                }
            except Exception as exc:
                platform_sms_balance = {"balance": 0, "unit": "unknown", "provider": "", "ok": False, "error": str(exc)}
            _cache_set(cache_key, platform_sms_balance, 300)

    saas_pending_count = 0
    saas_pending_invoice_count = 0
    saas_active_stolen_count = 0
    saas_pending_ticket_count = 0
    saas_notification_items = []
    saas_notification_count = 0
    if is_platform_superadmin and path.startswith("/saas-admin/"):
        counter_cache_key = "iranfixit:saas_nav_counters:v1"
        cached_counters = _cache_get(counter_cache_key)
        if not isinstance(cached_counters, dict):
            stolen_cache_key = "iranfixit:saas_active_stolen_count:v1"
            saas_active_stolen_count = _cache_get(stolen_cache_key)
            if saas_active_stolen_count is None:
                snapshot = PlatformDashboardSnapshot.objects.filter(key="operational").only("payload").first()
                saas_active_stolen_count = int((snapshot.payload if snapshot else {}).get("active_stolen_count") or 0)
                _cache_set(stolen_cache_key, saas_active_stolen_count, 180)
            cached_counters = {
                "pending": AccountProfile.objects.filter(status="pending").count(),
                "invoices": SaasPurchaseInvoice.objects.filter(status="pending_payment").count(),
                "tickets": SupportTicket.objects.filter(
                    status__in=[SupportTicket.STATUS_OPEN, SupportTicket.STATUS_PENDING_ADMIN],
                ).count(),
                "stolen": int(saas_active_stolen_count or 0),
            }
            _cache_set(counter_cache_key, cached_counters, 60)
        saas_pending_count = int(cached_counters.get("pending") or 0)
        saas_pending_invoice_count = int(cached_counters.get("invoices") or 0)
        saas_pending_ticket_count = int(cached_counters.get("tickets") or 0)
        saas_active_stolen_count = int(cached_counters.get("stolen") or 0)
        saas_notification_items = [
            {
                "title": "ثبت‌نام‌های در انتظار",
                "hint": "درخواست‌های تازه برای فعال‌سازی پنل",
                "count": saas_pending_count,
                "href": reverse("saas:registrations"),
                "icon": "user-cog",
            },
            {
                "title": "فاکتورهای پرداخت‌نشده",
                "hint": "پرداخت آنلاین یا تایید دستی لازم دارد",
                "count": saas_pending_invoice_count,
                "href": f"{reverse('saas:invoices')}?status=pending_payment",
                "icon": "receipt-text",
            },
            {
                "title": "گوشی‌های سرقتی فعال",
                "hint": "هشدارهای فعال و مشاهده‌های نیازمند بررسی",
                "count": saas_active_stolen_count,
                "href": f"{reverse('saas:stolen_phones')}?sighting=open",
                "icon": "shield-alert",
            },
            {
                "title": "تیکت‌های نیازمند پاسخ",
                "hint": "گفتگوهای پشتیبانی باز بین کاربران و سوپرادمین",
                "count": saas_pending_ticket_count,
                "href": reverse("saas:admin_tickets"),
                "icon": "life-buoy",
            },
        ]
        saas_notification_count = sum(item["count"] for item in saas_notification_items)

    platform_branding = getattr(request, "_iranfixit_platform_branding", None)
    if platform_branding is None:
        platform_branding = PlatformBrandingSetting.current()
        request._iranfixit_platform_branding = platform_branding

    return {
        "platform_branding": platform_branding,
        "current_organization": organization,
        "saas_account_profile": profile,
        "organization_membership": membership,
        "can_manage_internal_staff": bool(
            membership and membership.role in {"owner", "admin", "manager"}
        ),
        "is_platform_superadmin": is_platform_superadmin,
        "public_account_url": public_account_url,
        **public_account_defaults,
        "saas_pending_count": saas_pending_count,
        "saas_pending_invoice_count": saas_pending_invoice_count,
        "saas_active_stolen_count": saas_active_stolen_count,
        "saas_pending_ticket_count": saas_pending_ticket_count,
        "saas_notification_items": saas_notification_items,
        "saas_notification_count": saas_notification_count,
        "support_ticket_badge": support_ticket_badge,
        "dashboard_ad": dashboard_ad,
        "dashboard_ads": dashboard_ads,
        "app_version": getattr(settings, "APP_VERSION", ""),
        "current_panel_type": panel_type,
        "current_subscription_state": current_subscription_state,
        "panel_owner": owner,
        "panel_owner_name": panel_owner_name,
        "platform_sms_balance": platform_sms_balance,
        "support_impersonation_active": bool(getattr(request, "session", {}).get("support_admin_user_id")),
        "idle_logout_seconds": int(getattr(settings, "IRANFIXIT_IDLE_LOGOUT_SECONDS", 3600)),
    }
