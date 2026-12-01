from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import requires_csrf_token


@requires_csrf_token
def csrf_failure(request, reason=""):
    """Reject stale/invalid CSRF submissions with a Persian panel-friendly message."""
    message = "اعتبار فرم منقضی شده یا صفحه با توکن قدیمی ارسال شده است. صفحه را تازه‌سازی کنید و دوباره ثبت بزنید."
    # Never redirect to HTTP_REFERER here. It is client-controlled and a CSRF
    # failure must remain an explicit 403 response rather than becoming an open
    # redirect or a misleading successful navigation.
    if (request.path_info or "").startswith("/api/v1/"):
        response = JsonResponse({
            "ok": False,
            "api_version": "v1",
            "app_version": getattr(settings, "APP_VERSION", "dev"),
            "error": {"code": "csrf_failed", "message": message},
        }, status=403, json_dumps_params={"ensure_ascii": False})
        response["X-API-Version"] = "v1"
    else:
        response = render(request, "csrf_failure.html", {"reason": reason, "message": message}, status=403)
    response["Cache-Control"] = "no-store, max-age=0"
    return response
