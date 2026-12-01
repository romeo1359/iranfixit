from __future__ import annotations

import logging

from django.http import HttpResponseBadRequest, JsonResponse

from .input_security import contains_dangerous_markup

logger = logging.getLogger("iranfixit.security.input")

# Secret/cryptographic fields are opaque and should not be interpreted as user copy.
_IGNORED_PARTS = (
    "csrf", "password", "token", "secret", "signature", "authority", "merchant",
    "api_key", "private_key", "captcha", "otp", "webhook", "callback",
)


class PlainTextInputGuardMiddleware:
    """Reject executable markup in ordinary form text before it reaches a view.

    Django's auto-escaping and CSP remain the primary XSS controls. This guard is
    a second boundary for public and panel forms that are expected to contain
    plain text only. File bytes and JSON/API payloads are intentionally not
    inspected here.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in {"POST", "PUT", "PATCH"} and (
            request.content_type or ""
        ).split(";", 1)[0].strip().lower() in {
            "application/x-www-form-urlencoded",
            "multipart/form-data",
        }:
            try:
                for field, values in list(request.POST.lists())[:240]:
                    normalized_field = str(field or "").casefold()
                    if any(part in normalized_field for part in _IGNORED_PARTS):
                        continue
                    for value in values[:30]:
                        if contains_dangerous_markup(value):
                            logger.warning(
                                "Rejected active markup in form field",
                                extra={
                                    "path": request.path,
                                    "field": str(field)[:120],
                                    "user_id": getattr(getattr(request, "user", None), "pk", None),
                                },
                            )
                            message = "این فیلد شامل کد یا نشانه‌گذاری فعال است. فقط متن ساده وارد کنید."
                            if request.headers.get("X-Requested-With") == "XMLHttpRequest" or "application/json" in request.headers.get("Accept", ""):
                                return JsonResponse({"ok": False, "error": message, "field": field}, status=400)
                            return HttpResponseBadRequest(message, content_type="text/plain; charset=utf-8")
            except Exception:
                # Parsing errors are handled by Django/view validation. Never turn
                # this defensive layer into a source of 500 responses.
                logger.exception("Plain-text input guard could not inspect request")
        return self.get_response(request)
