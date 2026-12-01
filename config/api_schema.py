"""Machine-readable OpenAPI contract for IranFixit API v1."""
from __future__ import annotations

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.cache import cache_page

from config.api_common import api_view


def _operation(summary, *, security=False, body=False, params=None, workspace=False):
    value = {
        "summary": summary,
        "responses": {
            "200": {"description": "Successful API envelope"},
            "400": {"description": "Invalid request"},
            "401": {"description": "Authentication required"},
            "403": {"description": "Permission denied"},
            "422": {"description": "Validation error"},
        },
    }
    if security:
        value["security"] = [
            {"bearerAuth": []},
            {"cookieAuth": [], "csrfHeader": []},
        ]
    if body:
        value["requestBody"] = {
            "required": True,
            "content": {"application/json": {"schema": {"type": "object"}}},
        }
    operation_params = list(params or [])
    if workspace:
        operation_params.append({
            "name": "X-Organization-ID",
            "in": "header",
            "required": False,
            "description": "انتخاب فضای کاری؛ فقط سازمانی پذیرفته می‌شود که کاربر مالک آن یا عضو فعالش باشد.",
            "schema": {"type": "integer"},
        })
    if operation_params:
        value["parameters"] = operation_params
    return value


@cache_page(300)
@api_view(["GET"])
def openapi(request):
    path_id = {"name": "id", "in": "path", "required": True, "schema": {"type": "string", "format": "uuid"}}
    request_id = {"name": "request_id", "in": "path", "required": True, "schema": {"type": "integer"}}
    tracking = {"name": "tracking_code", "in": "path", "required": True, "schema": {"type": "string"}}
    owner_phone = {"name": "X-Owner-Phone", "in": "header", "required": True, "schema": {"type": "string"}}
    otp_token = {"name": "X-OTP-Token", "in": "header", "required": True, "schema": {"type": "string", "format": "uuid"}}
    schema = {
        "openapi": "3.0.3",
        "info": {
            "title": "IranFixit API",
            "version": f"v1 / {getattr(settings, 'APP_VERSION', 'dev')}",
            "description": "Versioned API for theft reports, auctions, suppliers, inventory alerts and online reception.",
        },
        "servers": [{"url": request.build_absolute_uri("/api/v1/").rstrip("/")}],
        "components": {
            "securitySchemes": {
                "cookieAuth": {"type": "apiKey", "in": "cookie", "name": settings.SESSION_COOKIE_NAME},
                "csrfHeader": {"type": "apiKey", "in": "header", "name": "X-CSRFToken"},
                "bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "opaque"},
            }
        },
        "paths": {
            "/health/": {"get": _operation("Service health")},
            "/session/": {"get": _operation("Session and CSRF bootstrap")},
            "/me/": {"get": _operation("Authenticated user and workspaces", security=True)},
            "/auth/captcha/": {"get": _operation("Issue a signed captcha")},
            "/auth/token/": {"post": _operation("Create mobile access and refresh tokens", body=True)},
            "/auth/token/refresh/": {"post": _operation("Rotate mobile token pair", body=True)},
            "/auth/sessions/": {"get": _operation("List this user's active mobile sessions", security=True)},
            "/auth/sessions/current/revoke/": {"post": _operation("Revoke the current mobile session", security=True)},
            "/auth/sessions/{session_id}/": {"delete": _operation("Revoke one of this user's mobile sessions", security=True)},
            "/auth/otp/send/": {"post": _operation("Send OTP", body=True)},
            "/auth/otp/verify/": {"post": _operation("Verify OTP or sign in with OTP", body=True)},
            "/theft/config/": {"get": _operation("Theft registration configuration")},
            "/theft/reports/": {"post": _operation("Register stolen device or start payment", body=True)},
            "/theft/reports/{tracking_code}/": {"get": _operation("Owner-protected theft report status", params=[tracking, owner_phone, otp_token])},
            "/auctions/": {"get": _operation("Public auction catalogue")},
            "/auctions/{id}/": {"get": _operation("Public auction detail", params=[path_id])},
            "/auctions/{id}/bids/": {"post": _operation("Place an auction bid", security=True, body=True, params=[path_id])},
            "/supplier/profile/": {"get": _operation("Supplier profile", security=True, workspace=True)},
            "/supplier/part-requests/": {"get": _operation("Supplier marketplace requests", security=True, workspace=True)},
            "/supplier/part-requests/{request_id}/offers/": {"post": _operation("Create or update supplier offer", security=True, body=True, params=[request_id], workspace=True)},
            "/inventory/alerts/": {"get": _operation("Workshop inventory availability alerts", security=True, workspace=True)},
            "/online-intake/": {"get": _operation("Workshop online reception opportunities", security=True, workspace=True)},
            "/online-intake/{id}/offers/": {"post": _operation("Create or update online reception offer", security=True, body=True, params=[path_id], workspace=True)},
            "/notifications/": {"get": _operation("Unified notification feed", security=True, workspace=True)},
            "/notifications/{notification_id}/read/": {"post": _operation("Mark a notification in the selected workshop as read", security=True, body=True, workspace=True)},
            "/dashboard/summary/": {"get": _operation("Workshop dashboard date, operational counts, SMS allowance, panel validity and uncleared checks", security=True, workspace=True)},
            "/workshop/repairs/": {"get": _operation("Tenant-scoped workshop repair buckets", security=True, workspace=True)},
            "/workshop/receptions/": {"get": _operation("Paginated reception register; role and active-workshop scoped", security=True, params=[{"name": "bucket", "in": "query", "schema": {"type": "string", "enum": ["working", "ready", "waiting_part", "waiting_coordination", "archive"]}}, {"name": "status", "in": "query", "schema": {"type": "string"}}, {"name": "q", "in": "query", "schema": {"type": "string"}}, {"name": "page", "in": "query", "schema": {"type": "integer"}}, {"name": "page_size", "in": "query", "schema": {"type": "integer"}}], workspace=True)},
            "/workshop/receptions/{repair_id}/": {"get": _operation("Reception details without device secrets or IMEI", security=True, params=[path_id], workspace=True)},
            "/workshop/theft/": {"get": _operation("Operator-owned theft sightings and account-owned theft reports", security=True, workspace=True)},
            "/workshop/theft/sightings/{sighting_id}/review/": {"post": _operation("Review or close a theft sighting created by this operator", security=True, body=True, workspace=True)},
            "/finance/report/": {"get": _operation("Tenant-scoped financial report", security=True, workspace=True)},
            "/people/debtors/": {"get": _operation("Tenant-scoped debtor and creditor list", security=True, workspace=True)},
        },
    }
    result = JsonResponse(schema, json_dumps_params={"ensure_ascii": False})
    result["X-API-Version"] = "v1"
    result["Cache-Control"] = "public, max-age=300"
    return result
