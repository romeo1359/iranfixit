"""Stable, versioned HTTP contracts for web and native IranFixit clients."""
from __future__ import annotations

from django.conf import settings
from django.middleware.csrf import get_token
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from saas.services import public_schema_context
from config.api_common import response as _response


@require_GET
def api_root(request):
    return _response({
        "name": "IranFixit API",
        "auth": ["Django session + CSRF", "mobile Bearer access + rotating refresh token"],
        "mobile_auth": {
            "type": "Bearer",
            "login": request.build_absolute_uri(reverse("api-v1:mobile-token")),
            "refresh": request.build_absolute_uri(reverse("api-v1:mobile-token-refresh")),
            "access_token_ttl_seconds": getattr(settings, "MOBILE_API_ACCESS_TOKEN_SECONDS", 900),
        },
        "endpoints": {
            "health": request.build_absolute_uri(reverse("api-v1:health")),
            "session": request.build_absolute_uri(reverse("api-v1:session")),
            "me": request.build_absolute_uri(reverse("api-v1:me")),
            "mobile_token": request.build_absolute_uri(reverse("api-v1:mobile-token")),
            "mobile_token_refresh": request.build_absolute_uri(reverse("api-v1:mobile-token-refresh")),
            "mobile_sessions": request.build_absolute_uri(reverse("api-v1:mobile-sessions")),
            "openapi": request.build_absolute_uri(reverse("api-v1:openapi")),
            "theft": request.build_absolute_uri(reverse("api-v1:theft-config")),
            "auctions": request.build_absolute_uri(reverse("api-v1:auctions")),
            "supplier": request.build_absolute_uri(reverse("api-v1:supplier-profile")),
            "inventory_alerts": request.build_absolute_uri(reverse("api-v1:inventory-alerts")),
            "online_intake": request.build_absolute_uri(reverse("api-v1:online-intake")),
            "notifications": request.build_absolute_uri(reverse("api-v1:notifications")),
            "dashboard_summary": request.build_absolute_uri(reverse("api-v1:dashboard-summary")),
            "workshop_repairs": request.build_absolute_uri(reverse("api-v1:workshop-repairs")),
            "workshop_theft": request.build_absolute_uri(reverse("api-v1:workshop-theft")),
            "financial_report": request.build_absolute_uri(reverse("api-v1:financial-report")),
            "debtors": request.build_absolute_uri(reverse("api-v1:debtors")),
            "otp_send": request.build_absolute_uri(reverse("api-v1:otp-send")),
            "otp_verify": request.build_absolute_uri(reverse("api-v1:otp-verify")),
        },
    })


@require_GET
def api_health(request):
    return _response({"status": "healthy"})


@never_cache
@require_GET
def api_session(request):
    return _response({
        "authenticated": bool(request.user.is_authenticated),
        "csrf_token": get_token(request),
        "login_url": request.build_absolute_uri(settings.LOGIN_URL),
    })


@never_cache
@require_GET
def api_me(request):
    if not request.user.is_authenticated:
        return _response(status=401, error={
            "code": "authentication_required",
            "message": "برای دریافت پروفایل باید وارد حساب شوید.",
        })

    from config.api_auth import _user_payload

    with public_schema_context():
        payload = _user_payload(request.user)
    return _response(payload)
