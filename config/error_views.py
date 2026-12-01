from __future__ import annotations

import logging

from django.contrib import messages
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods

from saas.models import Organization, OrganizationMembership, SupportTicket, SupportTicketMessage
from config.input_security import validate_plain_text
from saas.services import public_schema_context


logger = logging.getLogger("iranfixit.error_reports")


def _report_wants_json(request):
    return (
        "application/json" in request.headers.get("Accept", "").lower()
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
    )


def _safe_report_return_path(request, path):
    if path and url_has_allowed_host_and_scheme(
        path,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return path
    return "/"


def _error_report_organization(request, user, technical_payload):
    """Resolve the report tenant without trusting browser supplied fields.

    The technical payload is stored server-side under a random cache token, so
    its organization/schema is a safe source even when the error page itself
    was rendered for an anonymous request. Authenticated reports are restricted
    to an organization the user owns or actively belongs to.
    """
    payload = technical_payload if isinstance(technical_payload, dict) else {}
    payload_org_id = payload.get("organization_id")
    payload_schema = str(payload.get("schema_name") or "").strip()
    request_org_id = getattr(getattr(request, "organization", None), "pk", None)

    with public_schema_context():
        if not user:
            if not payload:
                return None
            query = Organization.objects.all()
            if payload_org_id:
                organization = query.filter(pk=payload_org_id).first()
                if organization:
                    return organization
            if payload_schema and payload_schema != "public":
                return query.filter(schema_name=payload_schema).first()
            return None

        allowed = Organization.objects.filter(
            Q(owner_id=user.id)
            | Q(memberships__user_id=user.id, memberships__status="active")
        ).distinct()
        if getattr(user, "is_superuser", False):
            allowed = Organization.objects.all()
        for candidate_id in (request_org_id, payload_org_id):
            if candidate_id:
                organization = allowed.filter(pk=candidate_id).first()
                if organization:
                    return organization
        if payload_schema and payload_schema != "public":
            organization = allowed.filter(schema_name=payload_schema).first()
            if organization:
                return organization
        membership = (
            OrganizationMembership.objects.select_related("organization")
            .filter(user_id=user.id, status="active")
            .order_by("-is_primary", "id")
            .first()
        )
        if membership:
            return membership.organization
        return allowed.order_by("-updated_at", "-id").first()


def _safe_request_debug_context(request):
    sensitive_words = ("password", "token", "csrf", "secret", "api_key", "authorization", "cookie")
    post_keys = [key for key in request.POST.keys() if not any(word in key.lower() for word in sensitive_words)]
    return {
        "query_string": (request.META.get("QUERY_STRING") or "")[:1000],
        "post_keys": post_keys[:80],
        "content_type": request.META.get("CONTENT_TYPE", ""),
        "accept": request.META.get("HTTP_ACCEPT", ""),
    }




def _human_error_summary(payload, path):
    """Build a precise but secret-free explanation for the ticket conversation."""
    if not payload:
        return (
            "گزارش خطا ثبت شد، اما مرورگر جزئیات فنی این رخداد را در اختیار سامانه قرار نداد.\n"
            f"بخش درگیر: {path or 'صفحه نامشخص'}\n"
            "برای بررسی دقیق، زمان رخداد و کاری که انجام می‌دادید را در همین گفتگو بنویسید."
        )
    exc_type = str(payload.get("exception_type") or "خطای فنی")
    exc_text = str(payload.get("exception") or "").strip()[:1200]
    frame = payload.get("application_frame") or {}
    file_name = str(frame.get("file") or "بخش داخلی نامشخص")
    function = str(frame.get("function") or "تابع نامشخص")
    line = frame.get("line") or "-"
    source = str(frame.get("source") or "").strip()[:500]

    cause = "کد این بخش هنگام پردازش درخواست با خطای پیش‌بینی‌نشده متوقف شده است."
    action = "توسعه‌دهنده باید محل درج‌شده را با داده همین tenant بررسی و تست بازگشتی اضافه کند."
    lower = exc_text.casefold()
    if "can't update tenant outside" in lower or "cannot update tenant outside" in lower:
        if "/repairs/technicians/" in (path or "") or "/account/memberships/" in (path or ""):
            cause = (
                "اطلاعات عمومی سازمان/عضویت نشان می‌دهد عضویت تعمیرکار هنوز فعال یا در انتظار بوده، اما رکورد عملیاتی همان تعمیرکار "
                "در schema تعمیرگاه حذف، غیرفعال یا همگام‌نشده است. کد قدیمی هنگام دعوت یا نمایش فهرست، "
                "به‌جای بازیابی رکورد تکنسین تلاش کرده خود سازمان عمومی را از داخل schema تعمیرگاه ذخیره کند."
            )
            action = (
                "عضویت از public خوانده شود؛ سپس رکورد Technician با همان organization_id و user_id در schema "
                "تعمیرگاه بازیابی یا ایجاد شود. ذخیره مستقیم Organization از صفحه تعمیرکار انجام نشود."
            )
        else:
            cause = (
                "کد تلاش کرده اطلاعات عمومی سازمان/عضویت را در حالی ذخیره کند که اتصال دیتابیس "
                "داخل schema یک تعمیرگاه بوده است. این داده باید فقط در schema عمومی ذخیره شود."
            )
            action = (
                "عملیات Organization و OrganizationMembership داخل public schema اجرا شود و عملیات تعمیرکار/پذیرش "
                "به‌صورت جداگانه داخل schema همان تعمیرگاه انجام شود."
            )
    elif "devices_device.device_type" in lower or "devices_device.serial_number" in lower:
        cause = (
            "ساختار جدول دستگاه در schema تعمیرگاه از کد برنامه عقب‌تر است؛ فیلدهای نوع دستگاه/SN "
            "در کد وجود دارند اما migration متناظر روی PostgreSQL همان tenant اجرا نشده یا migration history با schema فیزیکی ناهماهنگ است."
        )
        action = (
            "ابتدا migrationهای tenant با `python manage.py migrate_tenant_schemas` اجرا و سپس با "
            "`python manage.py verify_tenant_schema_health` بررسی شوند. migration محافظ devices.0026 نیز schemaهای restoreشده و ناهماهنگ را ترمیم می‌کند."
        )
    elif exc_type == "FieldError" or "cannot resolve keyword" in lower:
        cause = "کد صفحه نام فیلدی را در Query استفاده کرده که در مدل دیتابیس وجود ندارد یا نام آن تغییر کرده است."
        action = "Query همان تابع باید با فیلد واقعی مدل هماهنگ شود و migrationهای tenant کنترل شوند."
    elif "relation" in lower and "does not exist" in lower:
        cause = "جدول یا ایندکس موردنیاز در schema فعال ساخته نشده است."
        action = "وضعیت migration همان tenant بررسی و migration ناقص تکمیل شود؛ جدول داده حذف نشود."
    elif exc_type in {"ProgrammingError", "OperationalError"}:
        cause = "دیتابیس هنگام اجرای Query پاسخ معتبر نداده است؛ معمولاً migration ناقص یا SQL ناسازگار است."
        action = "Query و migration schema درج‌شده در گزارش فنی بررسی شود."
    elif exc_type == "NoReverseMatch":
        cause = "نام یا پارامتر مسیر URL در قالب یا view با تعریف urls.py هماهنگ نیست."
        action = "نام مسیر و آرگومان‌های reverse/url در محل درج‌شده اصلاح شود."
    elif exc_type in {"TemplateSyntaxError", "TemplateDoesNotExist"}:
        cause = "قالب صفحه وجود ندارد یا دستور Django Template در آن نامعتبر است."
        action = "قالب مرتبط با این مسیر و تگ درج‌شده بررسی شود."
    elif exc_type == "AttributeError":
        cause = "کد از ویژگی یا متدی استفاده کرده که روی شیء فعلی وجود ندارد یا مقدار آن خالی است."
        action = "نوع و مقدار شیء در تابع درج‌شده کنترل و حالت خالی مدیریت شود."
    elif exc_type == "IntegrityError" or "duplicate key" in lower:
        cause = "ثبت داده با محدودیت یکتا یا رابطه دیتابیس تداخل داشته است."
        action = "رکورد تکراری و منطق get_or_create/update_or_create همان بخش بررسی شود."
    elif exc_type == "ValidationError":
        cause = "داده ورودی با قواعد مدل یا فرم سازگار نبوده است."
        action = "پیام اعتبارسنجی باید قبل از ذخیره و کنار همان فیلد به کاربر نمایش داده شود."

    location = f"{file_name} → {function}() → خط {line}"
    rows = [
        "گزارش خودکار محل عیب",
        f"بخش درگیر: {path or payload.get('path') or 'صفحه نامشخص'}",
        f"محل دقیق در برنامه: {location}",
        f"نوع خطا: {exc_type}",
        f"شرح فنی کوتاه: {exc_text or '-'}",
        f"schema هنگام خطا: {payload.get('schema_name') or '-'}",
        f"شناسه پنل هنگام خطا: {payload.get('organization_id') or '-'}",
        f"علت قابل‌فهم: {cause}",
        f"اقدام لازم: {action}",
    ]
    if source:
        rows.append(f"دستور درگیر: {source}")
    rows.append("Traceback کامل فقط در تب «گزارش فنی» سوپرادمین نگهداری می‌شود.")
    return "\n".join(rows)


def page_not_found(request, exception=None):
    # Error pages must remain renderable when the database connection failed.
    request._skip_saas_context = True
    return render(request, "errors/404.html", status=404)


def server_error(request):
    # Avoid a second database-dependent failure while rendering the 500 page.
    request._skip_saas_context = True
    return render(request, "errors/500.html", status=500)


@require_http_methods(["POST"])
def report_error(request):
    path = (request.POST.get("path") or request.META.get("HTTP_REFERER") or "").strip()[:500]
    message, message_error = validate_plain_text(request.POST.get("message"), field_label="توضیح خطا", max_length=2000)
    contact, contact_error = validate_plain_text(request.POST.get("contact"), field_label="اطلاعات تماس", max_length=160, multiline=False)
    if message_error or contact_error:
        error_text = message_error or contact_error
        if _report_wants_json(request):
            return JsonResponse({"ok": False, "error": error_text}, status=400)
        messages.error(request, error_text)
        return redirect(_safe_report_return_path(request, path))
    token = (request.POST.get("error_report_token") or "").strip()
    technical_payload = cache.get(f"iranfixit:error-report:{token}") if token else None
    user = request.user if getattr(request.user, "is_authenticated", False) else None
    # Anonymous error reports are accepted only when the server generated a
    # short-lived diagnostic token.  Previously any public POST could create a
    # high-priority support ticket, which was abused for spam.
    if user is None and not isinstance(technical_payload, dict):
        error_text = "گزارش ناشناس معتبر نیست یا زمان آن به پایان رسیده است."
        if _report_wants_json(request):
            return JsonResponse({"ok": False, "error": error_text}, status=400)
        messages.error(request, error_text)
        return redirect(_safe_report_return_path(request, path))
    organization = _error_report_organization(request, user, technical_payload)
    logger.error(
        "Frontend error report",
        extra={
            "path": path,
            "error_report_message": message,
            "contact": contact,
            "user_id": getattr(user, "pk", None),
        },
    )
    try:
        with public_schema_context(), transaction.atomic():
            ticket = SupportTicket.objects.create(
                organization=organization,
                created_by=user,
                title=f"گزارش خطا: {path or 'صفحه نامشخص'}"[:180],
                category="technical",
                priority="high",
                status=SupportTicket.STATUS_OPEN,
                metadata={
                    "source": "error_report",
                    "path": path,
                    "contact": contact,
                    "reporter_scope": "authenticated" if user else "anonymous",
                    "context_source": (
                        "technical_payload" if technical_payload and organization else
                        "authenticated_membership" if organization else
                        "public"
                    ),
                    "user_agent": (request.META.get("HTTP_USER_AGENT") or "")[:260],
                },
            )
            user_body = "\n".join(
                part
                for part in [
                    f"مسیر: {path}" if path else "",
                    f"تماس: {contact}" if contact else "",
                    "توضیح کاربر:",
                    message or "توضیحی وارد نشده است.",
                ]
                if part
            )
            technical_lines = [
                "[IRANFIXIT_INTERNAL_DIAGNOSTIC]",
                "جزئیات فنی فقط برای سوپرادمین:",
                f"Method: {request.method}",
                f"Path: {path or request.get_full_path()}",
                f"Referer: {request.META.get('HTTP_REFERER', '-')}",
                f"User-Agent: {(request.META.get('HTTP_USER_AGENT') or '-')[:260]}",
                f"IP: {request.META.get('REMOTE_ADDR') or '-'}",
                f"User ID: {getattr(user, 'pk', '-')}",
                f"Request Debug: {_safe_request_debug_context(request)}",
            ]
            if technical_payload:
                technical_lines.extend([
                    f"Exception Type: {technical_payload.get('exception_type', '-')}",
                    f"Exception: {technical_payload.get('exception', '-')}",
                    f"Schema: {technical_payload.get('schema_name', '-')}",
                    f"Organization ID: {technical_payload.get('organization_id', '-')}",
                    f"Application Frame: {technical_payload.get('application_frame', {})}",
                    "",
                    "Traceback:",
                    technical_payload.get("traceback", "-"),
                ])
            SupportTicketMessage.objects.create(
                ticket=ticket,
                sender=user,
                sender_is_admin=False,
                body=user_body,
                ip_address=request.META.get("REMOTE_ADDR") or None,
                user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:260],
            )
            SupportTicketMessage.objects.create(
                ticket=ticket,
                sender=None,
                sender_is_admin=False,
                body="[IRANFIXIT_SYSTEM_ERROR]\n" + _human_error_summary(technical_payload, path),
                ip_address=request.META.get("REMOTE_ADDR") or None,
                user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:260],
            )
            SupportTicketMessage.objects.create(
                ticket=ticket,
                sender=None,
                sender_is_admin=True,
                body="\n".join(technical_lines),
                ip_address=request.META.get("REMOTE_ADDR") or None,
                user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:260],
            )
            ticket.touch_from_message(sender_is_admin=False)
            if token:
                cache.delete(f"iranfixit:error-report:{token}")
        detail_url = (
            reverse("saas:support_ticket_detail", kwargs={"public_id": ticket.public_id})
            if user and not user.is_superuser
            else reverse("saas:admin_ticket_detail", kwargs={"public_id": ticket.public_id})
            if user and user.is_superuser
            else ""
        )
        if _report_wants_json(request):
            return JsonResponse({"ok": True, "ticket": str(ticket.public_id), "ticket_url": detail_url})
        # Error reports belong to the ticket conversation. Do not mirror the
        # technical report as a global toast that may cover the current page.
        return redirect(detail_url or "/")
    except Exception:
        logger.exception("Could not create support ticket for error report")
        if _report_wants_json(request):
            return JsonResponse({"ok": False, "error": "ثبت گزارش خطا انجام نشد. لطفاً چند لحظه بعد دوباره تلاش کنید."}, status=500)
        messages.error(request, "ثبت گزارش خطا انجام نشد. لطفاً چند لحظه بعد دوباره تلاش کنید.")
        return redirect("/")
