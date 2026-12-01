"""Shared primitives for the versioned IranFixit JSON API."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from decimal import Decimal
from functools import wraps

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.utils import timezone


logger = logging.getLogger("iranfixit.api")


@dataclass
class ApiError(Exception):
    code: str
    message: str
    status: int = 400
    fields: dict | None = None


def response(data=None, *, status=200, error=None, meta=None):
    payload = {
        "ok": error is None,
        "api_version": "v1",
        "app_version": getattr(settings, "APP_VERSION", "dev"),
    }
    if error is not None:
        payload["error"] = error
    else:
        payload["data"] = data if data is not None else {}
        if meta is not None:
            payload["meta"] = meta
    result = JsonResponse(payload, status=status, json_dumps_params={"ensure_ascii": False})
    result["X-API-Version"] = "v1"
    result["Cache-Control"] = "no-store"
    return result


def api_view(methods):
    allowed = {value.upper() for value in methods}

    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if request.method not in allowed:
                result = response(status=405, error={
                    "code": "method_not_allowed",
                    "message": "روش این درخواست پشتیبانی نمی‌شود.",
                })
                result["Allow"] = ", ".join(sorted(allowed))
                return result
            try:
                return view(request, *args, **kwargs)
            except ApiError as exc:
                error = {"code": exc.code, "message": exc.message}
                if exc.fields:
                    error["fields"] = exc.fields
                return response(status=exc.status, error=error)
            except ValidationError as exc:
                fields = getattr(exc, "message_dict", None)
                message = "; ".join(exc.messages) if getattr(exc, "messages", None) else "اطلاعات ارسالی معتبر نیست."
                return response(status=422, error={
                    "code": "validation_error",
                    "message": message,
                    **({"fields": fields} if fields else {}),
                })
            except Exception:
                logger.exception("Unhandled API error", extra={"path": request.path, "method": request.method})
                return response(status=500, error={
                    "code": "internal_error",
                    "message": "در پردازش درخواست خطای پیش‌بینی‌نشده رخ داد.",
                })

        return wrapped

    return decorator


def request_data(request):
    content_type = (request.content_type or "").split(";", 1)[0].strip().lower()
    if content_type == "application/json":
        try:
            value = json.loads((request.body or b"{}").decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError("invalid_json", "بدنه JSON معتبر نیست.", 400) from exc
        if not isinstance(value, dict):
            raise ApiError("invalid_json", "بدنه JSON باید یک object باشد.", 400)
        return value
    return request.POST


def require_authenticated(request):
    if not getattr(request.user, "is_authenticated", False):
        raise ApiError("authentication_required", "برای این عملیات باید وارد حساب شوید.", 401)
    return request.user


def require_organization(request, *, organization_type=None):
    require_authenticated(request)
    organization = getattr(request, "organization", None)
    if not organization:
        raise ApiError("workspace_required", "فضای کاری فعال برای این درخواست مشخص نیست.", 403)
    if organization_type and getattr(organization, "organization_type", "") != organization_type:
        raise ApiError("workspace_not_allowed", "این API برای نوع فضای کاری فعال قابل استفاده نیست.", 403)
    if getattr(organization, "status", "") not in {"trial", "active"}:
        raise ApiError("workspace_inactive", "فضای کاری فعال نیست.", 403)
    return organization


def require_capability(request, capability, *, roles=()):
    user = require_authenticated(request)
    from repairs.security import panel_capabilities_for_user

    capabilities = panel_capabilities_for_user(user)
    allowed = bool(capabilities.get(capability)) or capabilities.get("role") in set(roles)
    if user.is_superuser:
        allowed = True
    if not allowed:
        raise ApiError("permission_denied", "برای این عملیات دسترسی کافی ندارید.", 403)
    return capabilities


def page_number(request, queryset, serializer, *, default_size=25, max_size=100):
    try:
        page = max(int(request.GET.get("page", 1)), 1)
        page_size = min(max(int(request.GET.get("page_size", default_size)), 1), max_size)
    except (TypeError, ValueError) as exc:
        raise ApiError("invalid_pagination", "شماره یا اندازه صفحه معتبر نیست.", 400) from exc
    total = queryset.count()
    start = (page - 1) * page_size
    items = [serializer(item) for item in queryset[start:start + page_size]]
    return items, {
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": (total + page_size - 1) // page_size,
        "has_next": start + page_size < total,
        "has_previous": page > 1,
    }


def scalar(value):
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, "isoformat"):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.isoformat()
    return value


def absolute_url(request, value):
    if not value:
        return ""
    return request.build_absolute_uri(str(value))
