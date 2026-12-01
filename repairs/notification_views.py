"""SMS preferences and notification management.

Generated from the former monolithic ``repairs.views`` module.
"""
from django.http import HttpResponseForbidden
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.utils.http import url_has_allowed_host_and_scheme
from django.db.models import DecimalField, ExpressionWrapper, F, Q, Sum
from django.urls import reverse
from urllib.parse import quote
from .sms_templates import ensure_default_sms_templates, global_sms_template_context
from .sms_catalog import SMS_PATTERN_CATEGORY_BY_CODE, SMS_PATTERN_CATEGORY_LABELS, SMS_PATTERN_EVENTS, SMS_PATTERN_CODES, SMS_PATTERN_TITLE_BY_CODE, SMS_PLATFORM_CONTROLLED_CODES
from saas.decorators import workshop_admin_required
from saas.models import Organization
from .security import panel_capabilities_for_user


from .view_support import *
from .repair_services import *
from .sms_templates import global_sms_template_context

def _sms_preference_context(request):
    ensure_default_sms_templates()
    organization = getattr(request, "organization", None)
    protected_codes = set(SMS_PLATFORM_CONTROLLED_CODES)
    with global_sms_template_context():
        templates = list(SmsTemplate.all_objects.filter(organization__isnull=True).order_by("code", "id"))
    existing_preferences = {
        item.scenario_code: item
        for item in SmsScenarioPreference.all_objects.filter(organization=organization)
    } if organization else {}
    # The workshop screen is an extension of the platform policy, not a second
    # source of truth. Only active templates explicitly delegated to the tenant
    # are editable here.
    template_map = {
        item.code: item
        for item in templates
        if item.is_active and item.control_policy == "tenant"
    }
    rows = []
    for code, label, _category in SMS_PATTERN_EVENTS:
        if code in protected_codes:
            continue
        template = template_map.get(code)
        if not template:
            continue
        pref = existing_preferences.get(code)
        rows.append({
            "code": code,
            "label": label or SMS_PATTERN_TITLE_BY_CODE.get(code, code),
            "category": SMS_PATTERN_CATEGORY_LABELS.get(SMS_PATTERN_CATEGORY_BY_CODE.get(code, ""), ""),
            "template": template,
            "enabled": pref.is_enabled if pref else template.send_automatically,
            "platform_controlled": False,
        })
    return {
        "sms_preference_rows": rows,
        "protected_sms_codes": protected_codes,
    }

def sms_event_settings(request):
    organization = getattr(request, "organization", None)
    if not organization:
        messages.error(request, "سازمان فعال برای تنظیم رویدادهای پیامک پیدا نشد.")
        return redirect("repairs:notifications")

    context = _sms_preference_context(request)
    if request.method == "POST":
        saved = 0
        for row in context["sms_preference_rows"]:
            code = row["code"]
            if row["platform_controlled"]:
                continue
            preference, _ = SmsScenarioPreference.all_objects.get_or_create(
                organization=organization,
                scenario_code=code,
            )
            preference.is_enabled = request.POST.get(f"enabled_{code}") == "on"
            # One clear workshop switch: enabled queues the event SMS,
            # disabled prevents it from being created at all.
            preference.send_automatically = preference.is_enabled
            # روش ارسال و کد پترن فقط در تنظیمات سراسری سوپرادمین مدیریت می‌شود.
            preference.send_mode = "inherit"
            preference.pattern_code_override = ""
            preference.save()
            saved += 1
        messages.success(request, f"تنظیمات {saved} رویداد پیامکی ذخیره شد.")
        return redirect("repairs:sms_event_settings")

    return render(request, "repairs/sms_event_settings.html", context)

def notifications_management(request):
    ensure_default_sms_templates()
    provider = SmsProviderSetting.current()
    if request.method == "POST":
        action = request.POST.get("action")
        ids = request.POST.getlist("notification_ids")
        if action and action.startswith("resend_one:"):
            source = get_object_or_404(
                RepairNotification.objects.select_related("repair", "repair__organization"),
                pk=only_digits(action.split(":", 1)[1]),
                channel="sms",
            )
            if not source.can_manual_resend:
                wait_seconds = source.manual_resend_wait_seconds
                if wait_seconds:
                    messages.warning(request, f"ارسال مجدد دستی پس از ۱۰ دقیقه فعال می‌شود؛ حدود {max((wait_seconds + 59) // 60, 1)} دقیقه باقی مانده است.")
                else:
                    messages.warning(request, "این پیامک ارسال شده و نیاز به ارسال مجدد ندارد.")
                return redirect("repairs:notifications")
            recent_retry = RepairNotification.objects.filter(
                channel="sms",
                manual_note__contains=f"ارسال مجدد ردیف {source.pk}",
                created_at__gte=timezone.now() - timedelta(minutes=10),
            ).exists()
            if recent_retry:
                messages.warning(request, "برای این پیامک طی ۱۰ دقیقه اخیر یک ارسال مجدد ثبت شده است.")
                return redirect("repairs:notifications")
            resent = RepairNotification.objects.create(
                repair=source.repair,
                kind=source.kind,
                channel="sms",
                recipient=source.recipient,
                message=source.message,
                link=source.link,
                template_code=source.template_code,
                send_mode=source.send_mode,
                pattern_code=source.pattern_code,
                pattern_params=source.pattern_params,
                delivery_status="queued",
                manual_note=f"ارسال مجدد ردیف {source.pk}",
                is_sent=False,
            )
            ok, detail = send_or_mark_sms(resent, manual_note=f"ارسال مجدد ردیف {source.pk}")
            if ok:
                messages.success(request, "پیامک مجدداً ارسال شد.")
            else:
                messages.error(request, f"ارسال مجدد ناموفق بود: {detail}")
            return redirect("repairs:notifications")
        if action == "refresh_delivery":
            from .sms_reconciliation import reconcile_notification
            refreshed = 0
            for notification in RepairNotification.objects.filter(id__in=ids, channel="sms").select_related("repair"):
                reconcile_notification(notification, provider)
                refreshed += 1
            messages.success(request, f"وضعیت {refreshed} پیام با گزارش سرویس‌دهنده تطبیق داده شد.")
            return redirect("repairs:notifications")
        # This screen is an SMS outbox. Internal/chat/call notifications must
        # never appear in or be modified by SMS queue actions.
        qs = (
            RepairNotification.objects.filter(id__in=ids, channel="sms")
            if ids else RepairNotification.objects.none()
        )
        if action == "mark_sent":
            qs.update(is_sent=True, delivery_status="manual_done", sent_at=timezone.now(), manual_note="پیگیری دستی انجام شد")
        elif action == "mark_open":
            # Only provider-rejected rows with no submission ID or wallet effect
            # may be retried in-place. Accepted/refunded rows must use resend_one,
            # which creates a fresh idempotency and accounting record.
            resettable = qs.filter(
                delivery_status="failed",
                provider_message_id="",
                wallet_charged_at__isnull=True,
                wallet_refunded_at__isnull=True,
            )
            reset_count = resettable.update(
                is_sent=False, delivery_status="queued", sent_at=None,
                failed_at=None, error_message="",
            )
            if reset_count:
                messages.success(request, f"{reset_count} پیامکِ ردشده پیش از ارسال به صف بازگشت.")
            if len(ids) > reset_count:
                messages.warning(request, "پیامک‌های پذیرفته‌شده توسط سرویس قابل بازگردانی نیستند؛ برای ارسال مجدد از گزینهٔ ارسال مجدد استفاده کنید.")
        elif action == "delete":
            deleted, _ = qs.delete()
            messages.success(request, f"{deleted} رکورد انتخاب‌شده حذف شد.")
        elif action == "send_selected":
            ok_count = 0
            failed_count = 0
            last_message = ""
            sendable = qs.filter(
                delivery_status="queued",
                provider_message_id="",
                wallet_charged_at__isnull=True,
                wallet_refunded_at__isnull=True,
            )
            for notification in sendable:
                ok, last_message = send_or_mark_sms(notification, manual_note=request.POST.get("manual_note", ""))
                ok_count += 1 if ok else 0
                failed_count += 0 if ok else 1
            provider.refresh_from_db()
            balance_text = ""
            if ok_count and provider.last_credit_checked_at and provider.last_credit_unit != "unknown":
                balance_text = f" | موجودی پنل: {money_display(provider.last_credit_balance)} {provider.get_last_credit_unit_display()}"
            level = messages.success if ok_count else messages.error
            skipped_count = max(len(ids) - sendable.count(), 0)
            level(request, f"ارسال انجام شد: {ok_count} موفق، {failed_count} ناموفق، {skipped_count} مورد رد شد چون قبلاً برای سرویس ارسال شده یا وضعیت مالی دارد{balance_text}" + (f" | {last_message}" if failed_count and last_message else ""))
        elif action == "save_sms_preferences":
            return redirect("repairs:sms_event_settings")
        elif action in {"provider_save", "refresh_balance", "test_provider"}:
            messages.error(request, "تنظیمات و تست پنل پیامک از بخش سوپرادمین مدیریت می‌شود.")
            return redirect("repairs:notifications")
        elif action == "template_save":
            messages.error(request, "ویرایش پترن‌های سراسری فقط از پنل سوپرادمین مجاز است.")
            return redirect("repairs:notifications")
            code = request.POST.get("code", "")
            defaults = default_sms_templates().get(code, {"title": code, "body": ""})
            template, _ = sms_template_for_code(code, defaults)
            title = normalize_digits(request.POST.get("title", template.title)).strip() or template.title
            body = normalize_digits(request.POST.get("body", template.body)).strip() or template.body
            send_mode = request.POST.get("send_mode", "text")
            if send_mode not in dict(SmsTemplate.SEND_MODE):
                messages.error(request, "روش ارسال قالب معتبر نیست.")
                return redirect("repairs:notifications")
            pattern_code = normalize_digits(request.POST.get("pattern_code", "")).strip()
            pattern_variables = (request.POST.get("pattern_variables") or "").strip()
            valid, error = validate_sms_template_payload(body, send_mode, pattern_code, pattern_variables)
            if not valid:
                messages.error(request, error)
                return redirect("repairs:notifications")
            template.title = title
            template.body = body
            template.send_mode = send_mode
            template.pattern_code = pattern_code
            template.pattern_variables = pattern_variables
            template.is_active = request.POST.get("is_active") == "on"
            template.send_automatically = request.POST.get("send_automatically") == "on"
            template.save()
            messages.success(request, "قالب و تنظیمات ارسال پیامک ذخیره شد.")
        elif action == "queue_manual_sms":
            repair_code = normalize_digits(request.POST.get("repair_code", "")).strip()
            repair = Repair.objects.filter(code=repair_code).select_related("device", "device__customer").first()
            body = normalize_digits(request.POST.get("manual_message", "")).strip()
            recipient = normalize_phone(request.POST.get("manual_recipient", ""))
            if repair and body and recipient:
                RepairNotification.objects.create(
                    repair=repair,
                    kind="custom_sms",
                    channel="sms",
                    recipient=recipient,
                    message=body,
                    link=customer_review_url(request, repair),
                    delivery_status="queued",
                    is_sent=False,
                )
                messages.success(request, "پیامک دستی در صف ارسال قرار گرفت.")
            else:
                messages.error(request, "برای پیامک دستی، شماره قبض معتبر، گیرنده و متن پیام لازم است.")
        return redirect("repairs:notifications")

    kind = request.GET.get("kind") or ""
    channel = "sms"
    status_filter = request.GET.get("delivery_status") or ""
    qs = (
        RepairNotification.objects.select_related("repair", "repair__device", "repair__device__customer")
        .filter(channel="sms")
        .annotate(wallet_net_toman=ExpressionWrapper(
            F("wallet_charged_toman") - F("wallet_refunded_toman"),
            output_field=DecimalField(max_digits=12, decimal_places=2),
        ))
        .order_by("-created_at")
    )
    if kind:
        qs = qs.filter(kind=kind)
    if status_filter:
        qs = qs.filter(delivery_status=status_filter)
    notification_page = Paginator(qs, 30).get_page(request.GET.get("page") or 1)
    pagination_query = request.GET.copy()
    pagination_query.pop("page", None)
    counts = {
        "all": RepairNotification.objects.filter(channel="sms").count(),
        "open": RepairNotification.objects.filter(channel="sms", is_sent=False).count(),
        "sms_queue": RepairNotification.objects.filter(channel="sms", delivery_status__in=["queued", "submitted"]).count(),
        "sms_sent": RepairNotification.objects.filter(channel="sms", delivery_status__in=["sent", "manual_done"]).count(),
        "failed": RepairNotification.objects.filter(channel="sms", delivery_status="failed").count(),
        "courier": RepairNotification.objects.filter(channel="sms", kind="courier_requested", is_sent=False).count(),
        "paid": RepairNotification.objects.filter(channel="sms", kind="customer_paid").count(),
    }
    sms_wallet_totals = RepairNotification.objects.filter(channel="sms").aggregate(
        charged=Sum("wallet_charged_toman"),
        refunded=Sum("wallet_refunded_toman"),
    )
    counts["wallet_charged"] = sms_wallet_totals["charged"] or 0
    counts["wallet_refunded"] = sms_wallet_totals["refunded"] or 0
    counts["wallet_net"] = counts["wallet_charged"] - counts["wallet_refunded"]
    with global_sms_template_context():
        templates = list(SmsTemplate.all_objects.filter(organization__isnull=True).order_by("code", "id"))
    return render(
        request,
        "repairs/notifications.html",
        {
            "notifications": notification_page.object_list,
            "page_obj": notification_page,
            "pagination_query": pagination_query.urlencode(),
            "counts": counts,
            "active_kind": kind,
            "active_channel": channel,
            "active_delivery_status": status_filter,
            "kinds": RepairNotification.KIND,
            "channels": RepairNotification.CHANNEL,
            "delivery_statuses": RepairNotification.DELIVERY_STATUS,
            "provider": provider,
            "provider_choices": [
                choice for choice in SmsProviderSetting.PROVIDER
                if choice[0] in {"manual", "mock", "melipayamak", "maxsms"}
            ],
            "sms_templates": templates,
            "template_choices": SmsTemplate.CODE,
        },
    )
@require_http_methods(["POST"])
def mark_notification_read(request, notification_id):
    notification = get_object_or_404(RepairNotification, pk=notification_id)
    notification.is_read = True
    notification.save(update_fields=["is_read"])
    return JsonResponse({"ok": True})

__all__ = ['_sms_preference_context', 'sms_event_settings', 'notifications_management']


@workshop_admin_required
def customer_sms_settings(request):
    """Set event-level SMS overrides for one customer inside the active tenant."""
    organization = getattr(request, "organization", None)
    if not organization or organization.organization_type != "workshop":
        return HttpResponseForbidden("تنظیم پیامک مشتری فقط در پنل تعمیرگاه در دسترس است.")

    from django.core.paginator import Paginator
    from django.db import transaction
    from .models import CustomerSmsPreference

    query = normalize_digits(request.GET.get("q", "")).strip()
    customer_id = request.POST.get("customer_id") if request.method == "POST" else request.GET.get("customer_id")
    customers = Customer.objects.filter(organization=organization)
    if query:
        customers = customers.filter(Q(name__icontains=query) | Q(phone__icontains=query))
    customer_page = Paginator(customers.order_by("name", "id"), 20).get_page(request.GET.get("page") or 1)
    selected_customer = None
    if customer_id:
        selected_customer = get_object_or_404(
            Customer.objects.filter(organization=organization), pk=customer_id
        )

    tenant_templates = {
        item.code: item
        for item in SmsTemplate.all_objects.filter(
            organization__isnull=True, code__in=SMS_PATTERN_CODES, is_active=True,
            control_policy="tenant",
        )
    }
    tenant_defaults = {
        row.scenario_code: row.is_enabled
        for row in SmsScenarioPreference.all_objects.filter(organization=organization)
    }
    event_groups = []
    existing = {}
    if selected_customer:
        existing = {
            row.scenario_code: row.state
            for row in CustomerSmsPreference.all_objects.filter(
                organization=organization, customer=selected_customer,
            )
        }
    for category_key, category_label in SMS_PATTERN_CATEGORY_LABELS.items():
        if category_key in {"security"}:
            continue
        rows = []
        for code, title, event_category in SMS_PATTERN_EVENTS:
            if event_category != category_key or code not in tenant_templates:
                continue
            rows.append({
                "code": code,
                "title": title,
                "state": existing.get(code, "inherit"),
                "tenant_enabled": tenant_defaults.get(code, tenant_templates[code].send_automatically) if selected_customer else None,
            })
        if rows:
            event_groups.append({"key": category_key, "label": category_label, "rows": rows})

    if request.method == "POST":
        if not selected_customer:
            messages.error(request, "ابتدا مشتری تعمیرگاه را انتخاب کنید.")
            return redirect("repairs:customer_sms_settings")
        valid_codes = {
            code for code in tenant_templates
            if code not in SMS_PLATFORM_CONTROLLED_CODES
        }
        with transaction.atomic():
            for code in valid_codes:
                state = request.POST.get(f"customer_sms_{code}", "inherit")
                if state not in {"inherit", "enabled", "disabled"}:
                    continue
                if state == "inherit":
                    CustomerSmsPreference.all_objects.filter(
                        organization=organization, customer=selected_customer, scenario_code=code,
                    ).delete()
                    continue
                CustomerSmsPreference.all_objects.update_or_create(
                    organization=organization,
                    customer=selected_customer,
                    scenario_code=code,
                    defaults={"state": state, "modified_by": request.user},
                )
        messages.success(request, "تنظیم رفتار پیامکی مشتری ذخیره شد.")
        return redirect(f"{reverse('repairs:customer_sms_settings')}?customer_id={selected_customer.pk}&q={quote(query)}")

    return render(request, "repairs/customer_sms_settings.html", {
        "customer_page": customer_page,
        "query": query,
        "selected_customer": selected_customer,
        "event_groups": event_groups,
    })


@workshop_admin_required
def customer_sms_settings(request):
    messages.info(request, "تنظیم پیامک اکنون برای هر رویداد و به‌صورت یکپارچه انجام می‌شود، نه برای هر مشتری.")
    return redirect("repairs:sms_event_settings")


@login_required(login_url="/login/")
@require_POST
def send_workshop_information(request):
    organization = getattr(request, "organization", None)
    capabilities = panel_capabilities_for_user(request.user)
    if (request.user.is_superuser or not organization
            or organization.organization_type != "workshop"
            or not capabilities.get("sms")):
        return HttpResponseForbidden("دسترسی به ارسال اطلاعات تعمیرگاه مجاز نیست.")

    return_to = request.META.get("HTTP_REFERER", "")
    if not url_has_allowed_host_and_scheme(return_to, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return_to = reverse("repairs:list")
    from django.core.cache import cache
    phone = normalize_phone(request.POST.get("phone", ""))
    if len(phone) == 10 and phone.startswith("9"):
        phone = "0" + phone
    elif len(phone) == 12 and phone.startswith("98"):
        phone = "0" + phone[2:]
    if len(phone) != 11 or not phone.startswith("09"):
        messages.error(request, "شماره موبایل معتبر وارد کنید.")
        return redirect(return_to)

    throttle_key = f"workshop-info-sms:{organization.pk}:{phone}"
    if not cache.add(throttle_key, "queued", timeout=60):
        messages.info(request, "برای این شماره همین پیامک به‌تازگی ثبت شده است.")
        return redirect(return_to)
    from .repair_services import queue_workshop_information_sms
    notification = queue_workshop_information_sms(request, phone)
    if notification:
        messages.success(request, "پیامک اطلاعات تعمیرگاه برای ارسال در صف قرار گرفت.")
    else:
        cache.delete(throttle_key)
        messages.warning(request, "پیامک ثبت نشد؛ فعال‌بودن الگو و مجازبودن رویداد را بررسی کنید.")
    return redirect(return_to)
