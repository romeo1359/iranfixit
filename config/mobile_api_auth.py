"""Bearer authentication middleware for versioned native API requests."""
from __future__ import annotations

import logging
import re
from datetime import timedelta

from django.conf import settings
from django.db import OperationalError, ProgrammingError
from django.http import JsonResponse
from django.utils import timezone

from config.mobile_tokens import password_fingerprint, token_hash
from saas.models import AccountProfile, MobileApiSession


logger = logging.getLogger("iranfixit.api")
BEARER_PATTERN = re.compile(r"^Bearer\s+([A-Za-z0-9._~-]{32,200})$", re.IGNORECASE)
PUBLIC_TOKEN_PATHS = {
    "/api/v1/auth/token/",
    "/api/v1/auth/token/refresh/",
}


def _error(code: str, message: str, status: int):
    response = JsonResponse({
        "ok": False,
        "api_version": "v1",
        "app_version": getattr(settings, "APP_VERSION", "dev"),
        "error": {"code": code, "message": message},
    }, status=status, json_dumps_params={"ensure_ascii": False})
    response["X-API-Version"] = "v1"
    response["Cache-Control"] = "no-store"
    return response


class MobileApiAuthenticationMiddleware:
    """Resolve bearer tokens before CSRF and tenant-selection middleware.

    Browser/session API calls retain Django's session+CSRF checks. A valid
    bearer token is accepted without CSRF only when the request does not also
    carry a browser session cookie.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info or "/"
        if not path.startswith("/api/v1/") or path in PUBLIC_TOKEN_PATHS:
            return self.get_response(request)

        authorization = str(request.headers.get("Authorization") or "").strip()
        if not authorization:
            return self.get_response(request)
        match = BEARER_PATTERN.fullmatch(authorization)
        if not match:
            return _error("bearer_token_invalid", "توکن دسترسی معتبر نیست.", 401)

        now = timezone.now()
        try:
            session = (
                MobileApiSession.objects.select_related("user")
                .filter(access_token_hash=token_hash(match.group(1), "access"))
                .first()
            )
        except (OperationalError, ProgrammingError):
            logger.exception("Mobile API token storage is unavailable")
            return _error("authentication_unavailable", "سرویس ورود موقتاً در دسترس نیست.", 503)

        if (
            not session
            or session.revoked_at
            or session.access_expires_at <= now
            or not session.user.is_active
        ):
            return _error("access_token_expired", "نشست منقضی یا لغو شده است.", 401)
        if session.password_fingerprint != password_fingerprint(session.user):
            MobileApiSession.objects.filter(pk=session.pk, revoked_at__isnull=True).update(revoked_at=now)
            return _error("access_token_expired", "رمز حساب تغییر کرده است؛ دوباره وارد شوید.", 401)

        profile_status = AccountProfile.objects.filter(user_id=session.user_id).values(
            "status", "must_change_password"
        ).first()
        if not profile_status or profile_status["status"] != "active":
            return _error("account_inactive", "حساب برای استفاده از سامانه فعال نیست.", 403)
        if profile_status["must_change_password"]:
            return _error("password_change_required", "ابتدا رمز عبور حساب را تغییر دهید.", 403)

        request.user = session.user
        request.mobile_api_session = session
        request.mobile_api_authenticated = True
        if not request.COOKIES.get(settings.SESSION_COOKIE_NAME):
            request._dont_enforce_csrf_checks = True

        if not session.last_used_at or session.last_used_at <= now - timedelta(minutes=5):
            MobileApiSession.objects.filter(pk=session.pk, revoked_at__isnull=True).update(last_used_at=now)

        return self.get_response(request)
