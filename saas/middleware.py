from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import time
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import logout
from django.core.cache import cache
from django.http import HttpResponse, JsonResponse
from django.db import OperationalError, ProgrammingError, connection
from django.db.models import Q
from django.shortcuts import redirect
from django.template.loader import render_to_string

from .context import reset_current_organization_id, set_current_organization_id
from .logging_utils import new_request_id, reset_request_context, set_request_context
from .models import AccountProfile, Organization, OrganizationMembership, PlatformSiteStatusSetting
from .services import operational_schema_for_organization, public_schema_context


logger = logging.getLogger("iranfixit.security")

SITE_STATUS_CACHE_KEY = "iranfixit:platform-site-status:v1"


class SiteAvailabilityMiddleware:
    """Apply the shared public-site notice or maintenance policy.

    Public pages and regular workspaces are unavailable during maintenance.
    An authenticated superadmin, the dedicated superadmin login, health checks,
    static assets and financial callbacks are exempt. Public login and Django's
    generic admin entry remain blocked.
    """

    ALWAYS_OPEN_EXACT_PATHS = {
        "/health/",
        "/service-worker.js",
        "/favicon.ico",
        "/robots.txt",
        "/logout/",
        # A dedicated, superuser-only entrance prevents maintenance mode from
        # locking the platform owner out. The regular public login stays closed.
        "/saas-admin/login/",
    }
    ALWAYS_OPEN_PREFIXES = (
        "/static/",
        "/media/",
        "/payment/",
        "/pay/",
        "/theft-report/payment/",
        "/catalog/invoices/",
        "/api/v1/health/",
        "/error-report/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _site_status():
        try:
            cached = cache.get(SITE_STATUS_CACHE_KEY)
        except Exception:
            cached = None
        if cached:
            return cached
        try:
            with public_schema_context():
                setting = PlatformSiteStatusSetting.current()
                value = {
                    "mode": setting.mode,
                    "title": setting.title,
                    "message": setting.message,
                    "action_label": setting.action_label,
                    "action_url": setting.action_url,
                    "updated_at": setting.updated_at,
                }
            try:
                cache.set(SITE_STATUS_CACHE_KEY, value, timeout=20)
            except Exception:
                pass
            return value
        except (OperationalError, ProgrammingError):
            # Deployments remain reachable while the new migration is being applied.
            return {"mode": PlatformSiteStatusSetting.MODE_NORMAL}

    def __call__(self, request):
        path = request.path_info or "/"
        always_open = path in self.ALWAYS_OPEN_EXACT_PATHS or path.startswith(self.ALWAYS_OPEN_PREFIXES)
        # Health checks, static files and the private administrator login can
        # never be blocked by maintenance mode.  Avoid waking PostgreSQL for
        # these high-frequency/latency-sensitive requests when Redis is cold.
        status = (
            {"mode": PlatformSiteStatusSetting.MODE_NORMAL}
            if always_open
            else self._site_status()
        )
        request.platform_site_status = status
        user = getattr(request, "user", None)
        is_superadmin = bool(user and getattr(user, "is_authenticated", False) and getattr(user, "is_superuser", False))
        is_exempt = (
            is_superadmin
            or always_open
        )
        if status.get("mode") == PlatformSiteStatusSetting.MODE_MAINTENANCE and not is_exempt:
            if path.startswith("/api/v1/"):
                response = JsonResponse({
                    "ok": False,
                    "api_version": "v1",
                    "app_version": getattr(settings, "APP_VERSION", "dev"),
                    "error": {
                        "code": "maintenance",
                        "message": status.get("message") or "سامانه موقتاً در حال نگهداری است.",
                    },
                }, status=503, json_dumps_params={"ensure_ascii": False})
                response["X-API-Version"] = "v1"
                response["Cache-Control"] = "no-store, max-age=0"
                response["Retry-After"] = "3600"
                return response
            content = render_to_string("public_under_construction.html", {"site_status": status})
            response = HttpResponse(content, status=503, content_type="text/html; charset=utf-8")
            response["Cache-Control"] = "no-store, max-age=0"
            response["Retry-After"] = "3600"
            return response
        response = self.get_response(request)
        if (
            status.get("mode") == PlatformSiteStatusSetting.MODE_NOTICE
            and 200 <= response.status_code < 400
            and "text/html" in response.get("Content-Type", "")
            and not response.get("Content-Encoding")
            and not getattr(response, "streaming", False)
        ):
            closing_body = b"</body>"
            if closing_body in response.content:
                banner = render_to_string(
                    "partials/platform_site_notice.html",
                    {"site_status": status},
                ).encode(response.charset or "utf-8")
                response.content = response.content.replace(closing_body, banner + closing_body, 1)
                if response.has_header("Content-Length"):
                    del response["Content-Length"]
                response["Cache-Control"] = "no-store, max-age=0"
        return response


def _parsed_ip(value):
    try:
        return ipaddress.ip_address((value or "").strip())
    except ValueError:
        return None


def _trusted_proxy_networks():
    networks = []
    for value in getattr(settings, "TRUSTED_PROXY_CIDRS", []):
        try:
            networks.append(ipaddress.ip_network(value, strict=False))
        except ValueError:
            continue
    return networks


def _client_ip(request):
    remote_value = request.META.get("REMOTE_ADDR") or ""
    remote_ip = _parsed_ip(remote_value)
    networks = _trusted_proxy_networks()
    remote_is_trusted = bool(
        getattr(settings, "DJANGO_BEHIND_PROXY", False)
        and remote_ip
        and any(remote_ip in network for network in networks)
    )
    if not remote_is_trusted:
        return str(remote_ip) if remote_ip else "unknown"

    chain = [
        parsed
        for parsed in (
            _parsed_ip(value)
            for value in (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")
        )
        if parsed is not None
    ]
    chain.append(remote_ip)
    # Walk from the trusted proxy towards the client. This prevents a client
    # supplied left-most X-Forwarded-For value from bypassing rate limits.
    for candidate in reversed(chain):
        if any(candidate in network for network in networks):
            continue
        return str(candidate)
    return str(remote_ip)


class InactivityLogoutMiddleware:
    """Expire authenticated panel sessions after a period of real inactivity.

    HTML navigation and mutations count as activity. Background JSON polling
    does not refresh the idle clock, so notifications cannot keep an abandoned
    session alive forever.
    """

    SESSION_KEY = "iranfixit_last_activity_ts"
    EXEMPT_PREFIXES = (
        "/static/", "/media/", "/health/", "/service-worker.js",
        "/payment/", "/pay/", "/catalog/invoices/", "/api/v1/health/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _is_meaningful_activity(request):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            return True
        if request.headers.get("X-IranFixit-User-Activity") == "1":
            return True
        destination = (request.headers.get("Sec-Fetch-Dest") or "").lower()
        accept = (request.headers.get("Accept") or "").lower()
        return destination == "document" or "text/html" in accept

    @staticmethod
    def _inject_panel_assets(response, timeout):
        """Cover legacy/standalone panel templates that do not inherit our base."""
        if getattr(response, "streaming", False) or getattr(response, "status_code", 200) != 200:
            return response
        if response.get("Content-Encoding"):
            return response
        content_type = (response.get("Content-Type") or "").lower()
        if "text/html" not in content_type:
            return response
        try:
            content = response.content
        except (AttributeError, RuntimeError):
            return response
        static_url = (getattr(settings, "STATIC_URL", "/static/") or "/static/").rstrip("/")
        lower = content.lower()
        if b"form-responsive-27-0-80.css" not in content and b"</head>" in lower:
            style = f'<link rel="stylesheet" href="{static_url}/repairs/css/form-responsive-27-0-80.css">'.encode("utf-8")
            index = lower.rfind(b"</head>")
            content = content[:index] + style + content[index:]
            lower = content.lower()
        if b"idle-session.js" not in content and b"</body>" in lower:
            snippet = (
                f'<script>window.IRANFIXIT_IDLE_TIMEOUT_SECONDS={int(timeout)};</script>'
                f'<script src="{static_url}/repairs/js/idle-session.js" defer></script>'
            ).encode("utf-8")
            index = lower.rfind(b"</body>")
            content = content[:index] + snippet + content[index:]
        response.content = content
        return response

    def __call__(self, request):
        user = getattr(request, "user", None)
        path = request.path_info or "/"
        if (
            not user
            or not getattr(user, "is_authenticated", False)
            or path == "/logout/"
            or path.startswith(self.EXEMPT_PREFIXES)
        ):
            return self.get_response(request)

        timeout = int(getattr(settings, "IRANFIXIT_IDLE_LOGOUT_SECONDS", 3600) or 3600)
        now = int(time.time())
        try:
            last = int(request.session.get(self.SESSION_KEY) or 0)
        except (TypeError, ValueError):
            last = 0

        if last and now - last >= timeout:
            logout(request)
            if request.headers.get("X-Requested-With") == "XMLHttpRequest" or "application/json" in (request.headers.get("Accept") or ""):
                return JsonResponse({"ok": False, "error": "idle_session_expired", "login_url": settings.LOGIN_URL}, status=401)
            query = urlencode({"reason": "idle", "next": request.get_full_path()})
            return redirect(f"{settings.LOGIN_URL}?{query}")

        if not last or self._is_meaningful_activity(request):
            request.session[self.SESSION_KEY] = now
            request.session.set_expiry(timeout)

        response = self.get_response(request)
        # The middleware-level injection makes the inactivity contract universal
        # for authenticated HTML, including older standalone templates.
        return self._inject_panel_assets(response, timeout)


class TenantRequestContextMiddleware:
    """Attach request/tenant metadata to logs and response headers."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = request.META.get("HTTP_X_REQUEST_ID") or new_request_id()
        request.request_id = request_id
        user = getattr(request, "user", None)
        tokens = set_request_context(
            request_id=request_id,
            path=request.path_info or "/",
            user_id=getattr(user, "pk", None) if getattr(user, "is_authenticated", False) else None,
        )
        try:
            response = self.get_response(request)
            response["X-Request-ID"] = request_id
            return response
        finally:
            reset_request_context(tokens)


class RateLimitMiddleware:
    """Small cache-backed guard for public auth endpoints.

    OTP has database-level throttling too; this middleware blocks abusive traffic
    before it reaches heavier auth and SMS code paths.
    """

    DEFAULT_RULES = {
        "/login/": {"limit": 8, "window": 600, "scope": "ip_identifier"},
        "/saas-admin/login/": {"limit": 6, "window": 600, "scope": "ip"},
        "/auth/otp/send/": {"limit": 10, "window": 600, "scope": "ip_phone"},
        "/auth/otp/verify/": {"limit": 20, "window": 600, "scope": "ip_phone"},
        "/auth/captcha/": {"limit": 30, "window": 300, "scope": "ip", "methods": ["GET"], "name": "public_captcha"},
        "/repairs/map/reverse-geocode/": {"limit": 60, "window": 300, "scope": "ip", "methods": ["GET"], "name": "map_reverse_geocode"},
        "/repairs/map/search/": {"limit": 40, "window": 300, "scope": "ip", "methods": ["GET"], "name": "map_search"},
        "/api/imei/analyze/": {"limit": 30, "window": 300, "scope": "ip", "methods": ["GET"], "name": "imei_analyze"},
        "/forgot-password/": {"limit": 12, "window": 600, "scope": "ip"},
        "/error-report/": {"limit": 8, "window": 600, "scope": "ip"},
    }

    def __init__(self, get_response):
        self.get_response = get_response
        self.rules = getattr(settings, "SECURITY_RATE_LIMITS", self.DEFAULT_RULES)

    def __call__(self, request):
        path = request.path_info or ""
        rule = self.rules.get(path)
        if rule is None:
            rule = next(
                (
                    candidate
                    for prefix, candidate in self.rules.items()
                    if candidate.get("path_prefix") and path.startswith(prefix)
                ),
                None,
            )
        methods = set((rule or {}).get("methods", ["POST"]))
        if rule and request.method in methods:
            if self._is_limited(request, rule):
                if getattr(request, "_rate_limit_backend_unavailable", False):
                    if request.path_info.startswith("/api/v1/"):
                        return JsonResponse({
                            "ok": False,
                            "api_version": "v1",
                            "app_version": getattr(settings, "APP_VERSION", "dev"),
                            "error": {"code": "rate_limit_unavailable", "message": "کنترل امنیتی موقتاً در دسترس نیست؛ بعداً تلاش کنید."},
                        }, status=503, json_dumps_params={"ensure_ascii": False})
                    return HttpResponse("کنترل امنیتی موقتاً در دسترس نیست؛ بعداً تلاش کنید.", status=503)
                if request.path_info.startswith("/api/v1/"):
                    response = JsonResponse({
                        "ok": False,
                        "api_version": "v1",
                        "app_version": getattr(settings, "APP_VERSION", "dev"),
                        "error": {
                            "code": "rate_limited",
                            "message": "درخواست‌های زیادی ثبت شده است؛ چند دقیقه بعد دوباره تلاش کنید.",
                        },
                    }, status=429, json_dumps_params={"ensure_ascii": False})
                    response["X-API-Version"] = "v1"
                    response["Cache-Control"] = "no-store"
                    return response
                if request.path_info.startswith(("/auth/otp/", "/auth/captcha/", "/repairs/map/", "/api/imei/analyze/")):
                    return JsonResponse({"ok": False, "error": "درخواست‌های زیادی ثبت شده است؛ چند دقیقه بعد دوباره تلاش کنید."}, status=429)
                return HttpResponse("درخواست‌های زیادی ثبت شده است؛ چند دقیقه بعد دوباره تلاش کنید.", status=429)
        return self.get_response(request)

    def _identity(self, request, scope):
        ip = _client_ip(request)
        if scope == "ip_identifier":
            value = request.POST.get("identifier") or request.POST.get("phone") or ""
            return f"{ip}:{value.strip().lower()}"
        if scope == "ip_phone":
            value = request.POST.get("phone") or ""
            if not value and (request.content_type or "").split(";", 1)[0].strip().lower() == "application/json":
                try:
                    payload = json.loads((request.body or b"{}").decode("utf-8"))
                    value = payload.get("phone") or payload.get("reporter_phone") or "" if isinstance(payload, dict) else ""
                except (UnicodeDecodeError, json.JSONDecodeError):
                    value = ""
            return f"{ip}:{value.strip()}"
        return ip

    def _is_limited(self, request, rule):
        identity = self._identity(request, rule.get("scope", "ip"))
        digest = hashlib.sha256(identity.encode("utf-8", "ignore")).hexdigest()
        window = int(rule.get("window", 600))
        limit = int(rule.get("limit", 10))
        bucket = int(time.time() // window)
        rule_key = rule.get("name", request.path_info)
        key = f"rl:{rule_key}:{bucket}:{digest}"
        try:
            count = cache.incr(key)
        except ValueError:
            try:
                cache.set(key, 1, timeout=window + 30)
                count = 1
            except Exception as exc:
                logger.warning("Rate-limit cache is unavailable; request allowed", extra={"path": request.path_info, "error": str(exc)})
                # The privileged maintenance entrance must fail closed if its
                # shared anti-brute-force state cannot be trusted.
                fail_closed = bool(rule.get("fail_closed")) or request.path_info == "/saas-admin/login/"
                if fail_closed:
                    request._rate_limit_backend_unavailable = True
                return fail_closed
        except Exception as exc:
            logger.warning("Rate-limit cache is unavailable; request allowed", extra={"path": request.path_info, "error": str(exc)})
            fail_closed = bool(rule.get("fail_closed")) or request.path_info == "/saas-admin/login/"
            if fail_closed:
                request._rate_limit_backend_unavailable = True
            return fail_closed
        return count > limit


class PanelSubdomainMiddleware:
    """Route each authenticated role to its dedicated panel hostname.

    Role hosts are aliases of the shared panel entry point; authorization and
    tenant scoping still happen server-side and never rely on the hostname alone.
    """

    PUBLIC_EXACT_PATHS = {
        "/", "/health/", "/service-worker.js", "/favicon.ico", "/robots.txt",
        "/sitemap.xml", "/login/", "/logout/", "/register/", "/signup/",
        "/forgot-password/", "/auth/captcha/", "/repair-request/", "/repair-estimate/",
        "/repairs/devices/catalog-search/",
        "/theft-report/", "/theft-report/imei-lookup/", "/repairs/map/reverse-geocode/", "/repairs/map/search/",
        "/api/imei/analyze/", "/saas-admin/support-exit/",
        "/saas-admin/login/",
    }
    PUBLIC_PREFIXES = (
        "/static/", "/media/", "/auth/otp/", "/error-report/", "/r/",
        "/api/v1/",
        "/technicians/search/", "/workshops/search/", "/workshops/",
        "/auctions/", "/repairs/customer/", "/payment/", "/theft-report/payment/",
        "/catalog/invoices/", "/ads/",
    )

    ROLE_BY_PUBLIC_PROFILE = {
        "individual": "user",
        "workshop_owner": "workshop",
        "technician": "technician",
        "supplier": "supplier",
        "warranty_company": "warranty",
        "courier": "courier",
        "workshop_staff": "staff",
        "platform_admin": "admin",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def _role_key(self, request, user):
        path = request.path_info or "/"
        if getattr(user, "is_superuser", False) or path.startswith(("/saas-admin/", "/admin/")):
            return "admin"
        profile = AccountProfile.objects.filter(user=user).only("public_role").first()
        role = self.ROLE_BY_PUBLIC_PROFILE.get(getattr(profile, "public_role", ""), "user")
        if role == "staff":
            membership = (
                OrganizationMembership.objects.filter(user=user, status="active")
                .order_by("-is_primary", "id")
                .values_list("role", flat=True)
                .first()
            )
            if membership == "technician":
                return "technician"
            if membership == "courier":
                return "courier"
        return role

    def __call__(self, request):
        if not getattr(settings, "PANEL_SUBDOMAIN_ENABLED", False):
            return self.get_response(request)
        user = getattr(request, "user", None)
        path = request.path_info or "/"
        if not user or not getattr(user, "is_authenticated", False):
            return self.get_response(request)
        if path in self.PUBLIC_EXACT_PATHS or path.startswith(self.PUBLIC_PREFIXES):
            return self.get_response(request)

        role_key = self._role_key(request, user)
        role_domains = getattr(settings, "ROLE_PANEL_DOMAINS", {})
        target_domain = (role_domains.get(role_key) or getattr(settings, "PANEL_DOMAIN", "") or "").strip().lower()
        host = request.get_host().split(":", 1)[0].lower()
        role_domain_map = getattr(settings, "ROLE_PANEL_DOMAIN_MAP", {})
        request.role_panel_key = role_domain_map.get(host, "")
        if target_domain and host != target_domain:
            scheme = "https" if request.is_secure() or getattr(settings, "IS_PRODUCTION", False) else request.scheme
            target = f"{scheme}://{target_domain}{request.get_full_path()}"
            return redirect(target, preserve_request=request.method not in {"GET", "HEAD", "OPTIONS"})
        if not getattr(request, "role_panel_key", "") and target_domain and host == target_domain:
            request.role_panel_key = role_key
        return self.get_response(request)


class TenantMiddleware:
    """Resolve current tenant from support session, membership, domain, or default organization."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        organization = self.resolve_organization(request)
        request.organization = organization
        original_tenant = getattr(connection, "tenant", None)
        original_request_tenant = getattr(request, "tenant", None)
        tenant_switched = False

        # Shared role domains (workshop.*, technician.*, supplier.*, ...) are
        # initially opened on a safe shared tenant by TenantMainMiddleware.
        # Once authentication has resolved the user's real organization, all
        # tenant-app queries must run in that organization's schema. Merely
        # setting request.organization is not sufficient with django-tenants
        # and made imported repairs appear empty in every workspace.
        operational_tenant = organization
        if organization is not None and getattr(settings, "ENABLE_DJANGO_TENANTS", False):
            operational_schema = operational_schema_for_organization(organization)
            if operational_schema and operational_schema != getattr(organization, "schema_name", ""):
                operational_tenant = Organization.objects.filter(schema_name=operational_schema).first() or organization

        if (
            organization is not None
            and getattr(settings, "ENABLE_DJANGO_TENANTS", False)
            and hasattr(connection, "set_tenant")
            and getattr(connection, "schema_name", None) != getattr(operational_tenant, "schema_name", None)
        ):
            connection.set_tenant(operational_tenant)
            request.tenant = operational_tenant
            tenant_switched = True
        token = set_current_organization_id(getattr(organization, "pk", None))
        try:
            return self.get_response(request)
        finally:
            reset_current_organization_id(token)
            if tenant_switched:
                if original_tenant is not None and getattr(original_tenant, "schema_name", None):
                    connection.set_tenant(original_tenant)
                elif hasattr(connection, "set_schema_to_public"):
                    connection.set_schema_to_public()
                request.tenant = original_request_tenant

    def resolve_organization(self, request):
        path = request.path_info or "/"
        if path.startswith("/saas-admin/") or path.startswith("/admin/"):
            return None

        user = getattr(request, "user", None)
        role_panel_key = getattr(request, "role_panel_key", "")

        # Explicit support-mode impersonation is the only case in which a
        # platform superadmin may enter a tenant schema from a shared role host.
        if user and getattr(user, "is_authenticated", False) and getattr(user, "is_superuser", False):
            support_org_id = request.session.get("support_organization_id")
            if support_org_id and role_panel_key not in {"admin", "user"}:
                return Organization.objects.filter(pk=support_org_id).first()

        if user and getattr(user, "is_authenticated", False) and role_panel_key:
            # Shared role hostnames use one controlled database schema for the
            # cross-tenant marketplace, but the active organization is resolved
            # from the authenticated account and role. Never inherit the default
            # tenant as the user's business organization.
            if role_panel_key == "admin":
                if getattr(user, "is_superuser", False):
                    support_org_id = request.session.get("support_organization_id")
                    return Organization.objects.filter(pk=support_org_id).first() if support_org_id else None
                return None
            if role_panel_key == "user":
                return None
            from .tenant_routing import _tenant_for_user_role

            if role_panel_key == "api":
                # api.* is a shared transport host, not a business role. Resolve
                # the organization from the authenticated identity and endpoint
                # family; never fall back to the default tenant implicitly.
                if getattr(user, "is_superuser", False):
                    support_org_id = request.session.get("support_organization_id")
                    return Organization.objects.filter(pk=support_org_id).first() if support_org_id else None
                if path.startswith("/api/v1/supplier/"):
                    api_role = "supplier"
                elif path.startswith(("/api/v1/inventory/", "/api/v1/online-intake/", "/api/v1/finance/", "/api/v1/people/")):
                    profile_role = (
                        AccountProfile.objects.filter(user_id=user.pk)
                        .values_list("public_role", flat=True)
                        .first()
                    )
                    api_role = {
                        "technician": "technician",
                        "workshop_staff": "staff",
                    }.get(profile_role, "workshop")
                elif path.startswith("/api/v1/notifications/"):
                    profile_role = (
                        AccountProfile.objects.filter(user_id=user.pk)
                        .values_list("public_role", flat=True)
                        .first()
                    )
                    api_role = {
                        "supplier": "supplier", "technician": "technician",
                        "workshop_staff": "staff", "courier": "courier",
                        "warranty_company": "warranty", "workshop_owner": "workshop",
                    }.get(profile_role, "")
                else:
                    return None
                selected_organization_id = str(request.headers.get("X-Organization-ID") or "").strip()
                if selected_organization_id:
                    if not selected_organization_id.isdigit() or not api_role:
                        request.organization_selection_error = True
                        return None
                    expected_type = {
                        "workshop": Organization.TYPE_WORKSHOP,
                        "staff": Organization.TYPE_WORKSHOP,
                        "technician": Organization.TYPE_WORKSHOP,
                        "supplier": Organization.TYPE_SUPPLIER,
                        "courier": Organization.TYPE_COURIER,
                        "warranty": Organization.TYPE_WARRANTY,
                    }.get(api_role)
                    organization = Organization.objects.filter(
                        pk=int(selected_organization_id),
                        status__in=["trial", "active"],
                        organization_type=expected_type,
                    ).first() if expected_type else None
                    allowed = bool(organization and (
                        organization.owner_id == user.pk
                        or OrganizationMembership.objects.filter(
                            user_id=user.pk,
                            organization_id=organization.pk,
                            status="active",
                        ).exists()
                    ))
                    if not allowed:
                        request.organization_selection_error = True
                        return None
                    return organization
                return _tenant_for_user_role(user.pk, api_role) if api_role else None

            role_organization = _tenant_for_user_role(user.pk, role_panel_key)
            if role_organization is not None:
                return role_organization
            return None

        # Custom tenant domains resolve directly to their schema. Shared role
        # domains are handled above so they do not leak the default organization
        # into row-level tenant managers.
        resolved_tenant = getattr(request, "tenant", None)
        if resolved_tenant is not None and getattr(resolved_tenant, "schema_name", "public") != "public":
            # 127.0.0.1/localhost point at the default tenant only as a safe
            # bootstrap domain.  They are not a business boundary.  Let an
            # authenticated local user resolve to their actual membership so
            # imported repairs are visible while developing on port 8009.
            request_host = (request.get_host() or "").split(":", 1)[0].lower()
            local_bootstrap_domain = bool(
                request_host in {"127.0.0.1", "localhost"}
                and getattr(resolved_tenant, "is_default", False)
            )
            if not local_bootstrap_domain:
                return resolved_tenant

        if user and getattr(user, "is_authenticated", False):
            # Supplier catalog is owned by the supplier business itself. Resolve it
            # before generic membership lookup so a supplier who also has a workshop
            # membership is not incorrectly attached to the workshop tenant.
            try:
                profile = AccountProfile.objects.get(user=user)
            except AccountProfile.DoesNotExist:
                profile = None
            is_supplier_path = path.startswith("/supplier/catalog/")
            is_supplier_panel_path = path.startswith("/repairs/parts-market")
            has_supplier_identity = bool(profile and profile.public_role == "supplier")
            if (is_supplier_path or is_supplier_panel_path) and not has_supplier_identity:
                try:
                    from repairs.models import PartSeller
                    has_supplier_identity = PartSeller.objects.filter(user=user, is_active=True).exists()
                except Exception:
                    has_supplier_identity = False
            if is_supplier_panel_path and has_supplier_identity:
                try:
                    from .services import business_organization_for_user
                    return business_organization_for_user(user, Organization.TYPE_SUPPLIER, create_if_missing=True)
                except Exception:
                    return Organization.objects.filter(
                        Q(owner=user) | Q(
                            owner__isnull=True,
                            memberships__user=user,
                            memberships__role="owner",
                            memberships__status="active",
                        ),
                        organization_type=Organization.TYPE_SUPPLIER,
                        status__in=["pending", "trial", "active"],
                    ).distinct().order_by("-updated_at", "-id").first()
            if is_supplier_path and has_supplier_identity:
                # Never fall back to the default workshop tenant for the supplier catalogue.
                # If the supplier organization does not exist yet, the catalogue view creates
                # it from the approved AccountProfile / PartSeller record.
                return Organization.objects.filter(
                    Q(owner=user) | Q(
                        owner__isnull=True,
                        memberships__user=user,
                        memberships__role="owner",
                        memberships__status="active",
                    ),
                    organization_type=Organization.TYPE_SUPPLIER,
                    status__in=["pending", "trial", "active"],
                ).distinct().order_by("-updated_at", "-id").first()
            if getattr(user, "is_superuser", False):
                support_org_id = request.session.get("support_organization_id")
                if support_org_id:
                    return Organization.objects.filter(pk=support_org_id).first()
                return None
            membership = (
                OrganizationMembership.objects
                .select_related("organization")
                .filter(user=user, status="active", organization__status__in=["trial", "active"])
                .order_by("-is_primary", "id")
                .first()
            )
            if membership:
                return membership.organization
            owned_organizations = Organization.objects.filter(
                owner=user,
                status__in=["trial", "active"],
            ).order_by("-updated_at", "-id")
            if owned_organizations.exists():
                if profile and profile.public_role == "workshop_owner":
                    preferred = owned_organizations.filter(organization_type=Organization.TYPE_WORKSHOP).first()
                    if preferred:
                        return preferred
                if profile and profile.public_role == "supplier":
                    preferred = owned_organizations.filter(organization_type=Organization.TYPE_SUPPLIER).first()
                    if preferred:
                        return preferred
                return owned_organizations.first()
            if profile:
                if profile.public_role == "supplier" and path.startswith(("/workshop/catalog/", "/supplier/catalog/")):
                    return Organization.objects.filter(owner=user, organization_type=Organization.TYPE_SUPPLIER, status__in=["pending", "trial", "active"]).first()
                if profile.public_role == "supplier" and path.startswith("/repairs/parts-market"):
                    return Organization.objects.filter(owner=user, organization_type=Organization.TYPE_SUPPLIER, status__in=["pending", "trial", "active"]).first()
                if path.startswith("/account/"):
                    return None
                if profile.public_role in {"warranty_company", "courier", "technician"} and not path.startswith(("/auctions/", "/repair-request/")):
                    return None
            if path.startswith(("/workshop/catalog/", "/supplier/catalog/")):
                try:
                    from repairs.models import PartSeller
                    if PartSeller.objects.filter(user=user, is_active=True).exists():
                        return Organization.objects.filter(owner=user, organization_type=Organization.TYPE_SUPPLIER, status__in=["pending", "trial", "active"]).first()
                except Exception:
                    pass

        host = (request.get_host() or "").split(":", 1)[0].lower()
        custom = Organization.objects.filter(custom_domain__iexact=host, status__in=["trial", "active"]).first()
        if custom:
            return custom
        try:
            from .models import Domain
            domain = Domain.objects.select_related("tenant").filter(domain__iexact=host, tenant__status__in=["trial", "active"]).first()
            if domain:
                return domain.tenant
        except Exception:
            pass
        return Organization.objects.filter(is_default=True, status__in=["trial", "active"]).first()


class AccountStatusMiddleware:
    """Block professional accounts until platform approval without blocking public/account pages."""

    ALLOWED_PREFIXES = (
        "/account/",
        "/change-password/",
        "/logout/",
        "/static/",
        "/media/",
        "/auth/",
        "/login/",
        "/saas-admin/",
        "/admin/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _api_account_error(code, message):
        response = JsonResponse({
            "ok": False,
            "api_version": "v1",
            "app_version": getattr(settings, "APP_VERSION", "dev"),
            "error": {"code": code, "message": message},
        }, status=403, json_dumps_params={"ensure_ascii": False})
        response["X-API-Version"] = "v1"
        response["Cache-Control"] = "no-store"
        return response

    def __call__(self, request):
        user = getattr(request, "user", None)
        path = request.path_info or "/"
        if user and getattr(user, "is_authenticated", False) and not getattr(user, "is_superuser", False):
            profile = getattr(user, "saas_profile", None)
            if profile and profile.must_change_password and not path.startswith(("/change-password/", "/logout/", "/static/", "/media/")):
                if path.startswith("/api/v1/"):
                    if path in {"/api/v1/", "/api/v1/health/", "/api/v1/session/", "/api/v1/me/", "/api/v1/openapi.json"}:
                        return self.get_response(request)
                    return self._api_account_error(
                        "password_change_required",
                        "پیش از استفاده از عملیات پنل، رمز عبور حساب را تغییر دهید.",
                    )
                return redirect("saas:change_password")
            if profile and profile.status != "active" and not path.startswith(self.ALLOWED_PREFIXES):
                if path.startswith("/api/v1/"):
                    if path in {"/api/v1/", "/api/v1/health/", "/api/v1/session/", "/api/v1/me/", "/api/v1/openapi.json"}:
                        return self.get_response(request)
                    return self._api_account_error(
                        "account_inactive",
                        "حساب برای استفاده از این عملیات فعال نیست.",
                    )
                return redirect("saas:account_status")
        return self.get_response(request)


class SubscriptionRenewalPromptMiddleware:
    """Show the owner one renewal page after each new expiry fingerprint."""

    EXEMPT_PREFIXES = (
        "/account/renewal-required/", "/workshop/catalog/", "/supplier/catalog/",
        "/catalog/invoices/", "/logout/", "/static/", "/media/", "/auth/",
        "/login/", "/saas-admin/", "/admin/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        path = request.path_info or "/"
        organization = getattr(request, "organization", None)
        if (
            not user or not getattr(user, "is_authenticated", False)
            or getattr(user, "is_superuser", False)
            or not organization
            or organization.owner_id != user.id
            or path.startswith(self.EXEMPT_PREFIXES)
        ):
            return self.get_response(request)
        profile = getattr(user, "saas_profile", None)
        if not profile or profile.public_role != "workshop_owner":
            return self.get_response(request)
        try:
            from .renewals import renewal_expiry_snapshot
            from .services import public_schema_context
            with public_schema_context():
                snapshot = renewal_expiry_snapshot(organization)
        except Exception:
            return self.get_response(request)
        fingerprint = snapshot.get("fingerprint") or ""
        seen = str((profile.metadata or {}).get("renewal_prompt_fingerprint") or "")
        if fingerprint and fingerprint != seen:
            if path.startswith("/api/"):
                return JsonResponse({
                    "ok": False, "error": "renewal_required",
                    "message": "یکی از دوره‌های پنل منقضی شده است؛ ابتدا وضعیت تمدید را مشاهده کنید.",
                    "renewal_url": "/account/renewal-required/",
                }, status=402)
            return redirect("saas:renewal_required")
        return self.get_response(request)


class MigratedWorkshopProfileMiddleware:
    """Require migrated workshop owners to complete province and city first."""

    ALLOWED_PREFIXES = (
        "/repairs/workshop/", "/logout/", "/static/", "/media/",
        "/account/", "/change-password/", "/saas-admin/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        organization = getattr(request, "organization", None)
        path = request.path_info or "/"
        requires_completion = bool(
            user and getattr(user, "is_authenticated", False)
            and not getattr(user, "is_superuser", False)
            and organization
            and organization.organization_type == Organization.TYPE_WORKSHOP
            and (organization.schema_name or "").startswith("legacy_")
            and organization.owner_id == user.id
            and (not (organization.province or "").strip() or not (organization.city or "").strip())
        )
        if requires_completion and not path.startswith(self.ALLOWED_PREFIXES):
            if path.startswith("/api/"):
                return JsonResponse(
                    {"ok": False, "error": "پیش از ادامه استان و شهرستان پروفایل تعمیرگاه را تکمیل کنید."},
                    status=428,
                )
            return redirect("repairs:workshop")
        return self.get_response(request)
