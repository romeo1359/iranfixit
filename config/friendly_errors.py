from __future__ import annotations

import logging
import traceback
import uuid

from django.core.cache import cache
from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.http import Http404, HttpResponse
from django.db import connection
from django.shortcuts import render


logger = logging.getLogger("django.request")


class FriendlyErrorPageMiddleware:
    """Keep raw Django error pages out of user-facing flows, even in local demos."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, (Http404, PermissionDenied, SuspiciousOperation)):
            return None
        logger.exception("Unhandled request error", exc_info=exception, extra={"request": request})
        token = uuid.uuid4().hex
        extracted = traceback.extract_tb(exception.__traceback__)
        application_frame = None
        for frame in reversed(extracted):
            normalized = str(frame.filename or "").replace("\\", "/")
            if "/site-packages/" in normalized or "/django/" in normalized:
                continue
            if "/app/" in normalized:
                normalized = normalized.split("/app/", 1)[1]
            application_frame = {
                "file": normalized[-240:],
                "line": frame.lineno,
                "function": frame.name,
                "source": (frame.line or "")[:500],
            }
            break
        try:
            cache.set(
                f"iranfixit:error-report:{token}",
                {
                "exception_type": exception.__class__.__name__,
                "exception": str(exception),
                "path": request.get_full_path(),
                "method": request.method,
                "user_id": getattr(getattr(request, "user", None), "pk", None),
                "schema_name": getattr(request, "schema_name", "") or getattr(connection, "schema_name", ""),
                "organization_id": getattr(getattr(request, "organization", None), "pk", None),
                "application_frame": application_frame or {},
                "traceback": "".join(traceback.format_exception(type(exception), exception, exception.__traceback__))[-30000:],
                },
                3600,
            )
        except Exception:
            logger.warning("Could not persist friendly error report because cache is unavailable")
        try:
            return render(request, "errors/500.html", {"error_report_token": token}, status=500)
        except Exception:
            return HttpResponse("خطای سامانه رخ داد. لطفا بعدا دوباره تلاش کنید.", status=500)

    def process_response(self, request, response):
        path = getattr(request, "path_info", "") or ""
        if response.status_code == 404 and not path.startswith(("/static/", "/media/")):
            try:
                return render(request, "errors/404.html", status=404)
            except Exception:
                return response
        return response
