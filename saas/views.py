from __future__ import annotations
from repairs.sms_templates import global_sms_template_context, sms_all_variable_rows, sms_quick_variables_by_code
from repairs.sms_catalog import SMS_PATTERN_CATEGORY_BY_CODE, SMS_PATTERN_CATEGORIES, SMS_PATTERN_CODES, SMS_PATTERN_TITLE_BY_CODE, SMS_PLATFORM_CONTROLLED_CODES


from collections import Counter
from contextlib import nullcontext
import csv
import json
import hashlib
import hmac
import logging
import re
import secrets
import string
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlparse
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth import authenticate, get_user_model, login, update_session_auth_hash
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.cache import cache
from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.db.models import Count, F, Prefetch, Q, Sum, Value
from django.core.paginator import Paginator
from django.db.models.functions import Replace
from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.middleware.csrf import get_token
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST
from django.utils import timezone


@never_cache
@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
def superadmin_login(request):
    """Private platform-admin entry that remains available in maintenance mode.

    Authentication deliberately uses the username only and never falls back to
    phone/profile lookup. A valid non-superuser credential receives the same
    generic error as an invalid credential, so this endpoint cannot be used to
    enumerate privileged accounts.
    """
    host = request.get_host().split(":", 1)[0].strip().lower().rstrip(".")
    admin_hosts = {
        domain
        for domain, role in getattr(settings, "ROLE_PANEL_DOMAIN_MAP", {}).items()
        if role == "admin" and domain.split(".", 1)[0] == "admin"
    }
    configured_admin_host = (getattr(settings, "ROLE_PANEL_DOMAINS", {}).get("admin") or "").strip().lower()
    if configured_admin_host:
        admin_hosts.add(configured_admin_host)
    if not settings.IS_PRODUCTION:
        admin_hosts.update({"localhost", "127.0.0.1", "testserver"})
    if host not in admin_hosts:
        raise Http404

    if request.user.is_authenticated:
        if request.user.is_superuser:
            return redirect("saas:dashboard")
        # A workshop session may already exist on the parent domain.  The
        # emergency entry is intentionally usable during maintenance, so a
        # non-superuser session must not prevent the private administrator form
        # from being displayed.  Logging that session out also prevents Django
        # from rotating the wrong authenticated identity after a successful
        # platform-admin login.
        from django.contrib.auth import logout

        logout(request)

    error = ""
    username = (request.POST.get("username") or "").strip()
    if request.method == "POST":
        password = request.POST.get("password") or ""
        # Always pass submitted credentials through Django's password backend.
        # Its dummy password hash for an unknown username keeps failure timing
        # much closer to a real account and avoids a superuser enumeration side
        # channel. Privilege is checked only after successful authentication.
        user = authenticate(request, username=username, password=password) if username and password else None
        if user is not None and user.is_superuser and user.is_active:
            login(request, user)
            request.session.set_expiry(0)
            return redirect("saas:dashboard")
        error = "نام کاربری یا رمز عبور مدیر صحیح نیست."

    response = render(
        request,
        "saas/superadmin_login.html",
        {"error": error, "username": username},
        status=401 if error else 200,
    )
    response["Cache-Control"] = "no-store, max-age=0"
    response["Pragma"] = "no-cache"
    # This credential page needs no JavaScript or third-party network access.
    # Give it a substantially tighter CSP than the feature-rich application UI.
    response["Content-Security-Policy"] = (
        "default-src 'none'; base-uri 'none'; object-src 'none'; "
        "frame-ancestors 'none'; form-action 'self'; "
        "img-src 'self' data:; style-src 'self' 'unsafe-inline'; font-src 'self' data:"
    )
    response["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
    return response

from config.upload_security import validate_image_upload
from repairs.models import AIRepairGuidance, AuctionBid, AuctionItem, AuctionPartMatch, AuctionView, CustomerRepairRequest, IranProvince, OnlineRepairConnection, OnlineRepairLead, OnlineRepairOffer, PartOffer, PartRequest, PartRequestChatMessage, PartSeller, Repair, RepairIssueCost, RepairNotification, SmsProviderSetting, SmsTemplate, TheftReportPayment, WorkshopProfile
from repairs.sms_service import get_sms_balance, send_sms
from repairs.realtime import organization_group, publish
from repairs.chat_moderation import validate_chat_message
from repairs.sms_templates import (
    SMS_ALLOWED_VARIABLES,
    SMS_VARIABLE_LABELS,
    default_sms_templates,
    ensure_default_sms_templates,
    sms_template_for_code,
    upsert_global_sms_template,
    sms_pattern_variable_order,
    render_configured_sms,
    validate_sms_template_payload,
)
from repairs.views import normalize_digits, normalize_phone, only_digits
from repairs.view_support import canonical_iran_mobile, format_jalali_date, parse_jalali_date, sync_repair_invoice_total
from repairs.geography import canonical_iran_location, province_city_choices, valid_iran_location
from repairs.person_location import canonical_person_location
from billing.models import FinancialTransaction, Invoice, PaymentGatewaySetting
from devices.models import Device, ImeiReport, ImeiTheftSighting, TacDeviceIdentity
from technicians.models import Technician

from .decorators import active_account_required, catalog_access_required, platform_admin_required, workshop_admin_required
from .ssl_status import platform_ssl_status
from .models import (
    AccountProfile,
    AuctionValuationAssignment,
    CourierDeliveryMission,
    Organization,
    OrganizationMembership,
    OrganizationModuleSubscription,
    PlanModule,
    PlatformAdvertisement,
    PlatformAdvertisementClick,
    PlatformAISetting,
    PlatformImeiProviderSetting,
    PlatformAuditLog,
    PlatformBrandingSetting, PlatformHomeHero, PlatformTrustBadge, PlatformTaxSetting,
    PlatformHelpSetting,
    PlatformFeatureSetting,
    PlatformDashboardSnapshot,
    PartMarketFeeDebit,
    PlatformSiteStatusSetting,
    PlatformNewsItem,
    PlatformAnnouncement,
    PlatformAnnouncementDismissal,
    PlatformCatalogItem,
    PlatformImeiIdentity,
    PlatformTacIdentity,
    SupportTicket,
    SupportTicketMessage,
    ProductModule,
    DiscountCode,
    ReferralProgramSetting,
    SaasPurchaseInvoice,
    SaasPurchaseInvoiceItem,
    PlatformCardTransferSetting,
    SaasCardTransferProof,
    Subscription,
    SubscriptionPlan,
    SubscriptionRenewalReminder,
    WebPushSubscription,
    TheftRewardEscrow,
    TheftReportSetting,
)
from .models import normalize_membership_mobile
from .payment_reporting import TYPE_LABELS, collect_platform_payments
from .card_transfer_services import (
    card_transfer_amounts_match,
    card_transfer_confirmation_amount,
    digits as card_digits,
    parse_amount_toman,
    submit_saas_card_transfer,
)


from .services import (
    ROLE_GROUP_MAP,
    approve_profile,
    approve_profile_on_public_schema,
    activate_profile_without_blocking,
    provisioning_state,
    active_module_codes_for,
    active_subscription_for,
    append_technician_relationship_alert,
    public_schema_context,
    reconcile_technician_membership_record,
    set_technician_membership_status,
    tenant_schema_context,
    business_organization_for_user,
    ensure_default_modules,
    ensure_default_plans,
    reject_profile,
    role_home_url,
    sync_membership_group,
    subscription_state_for,
    add_months,
    plan_ends_at,
    operational_schema_for_organization,
    unique_org_slug,
)

User = get_user_model()
logger = logging.getLogger("iranfixit.saas")


def _public_schema_context():
    public_schema = getattr(settings, "PUBLIC_SCHEMA_NAME", "public")
    current_schema = getattr(connection, "schema_name", public_schema)
    if not getattr(settings, "ENABLE_DJANGO_TENANTS", False) or current_schema == public_schema:
        return nullcontext()
    try:
        from django_tenants.utils import schema_context
    except ImportError:
        return nullcontext()
    return schema_context(public_schema)


def _schema_context_for(schema_name):
    if not getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        return nullcontext()
    try:
        from django_tenants.utils import schema_context
    except ImportError:
        return nullcontext()
    return schema_context(schema_name)


def _dashboard_snapshot_get(key, *, max_age_seconds=None):
    """Read the last completed aggregate without recomputing tenant schemas."""
    try:
        snapshot = PlatformDashboardSnapshot.objects.filter(key=key).only("payload", "generated_at").first()
        if not snapshot:
            return None
        if max_age_seconds and snapshot.generated_at < timezone.now() - timedelta(seconds=max_age_seconds):
            return None
        payload = snapshot.payload
        if key == "operational" and isinstance(payload, dict):
            generated_at = payload.get("generated_at")
            if isinstance(generated_at, str):
                try:
                    payload["generated_at"] = datetime.fromisoformat(generated_at)
                except ValueError:
                    pass
            for row in payload.get("daily_receptions") or []:
                value = row.get("date") if isinstance(row, dict) else None
                if isinstance(value, str):
                    try:
                        row["date"] = date.fromisoformat(value)
                    except ValueError:
                        pass
        return payload
    except Exception:
        # This also keeps deployments safe while the snapshot migration is
        # being applied for the first time.
        return None


def _dashboard_snapshot_set(key, payload):
    """Persist a JSON-safe copy after a successful background refresh."""
    try:
        normalized = json.loads(json.dumps(payload, ensure_ascii=False, default=str))
        PlatformDashboardSnapshot.objects.update_or_create(
            key=key,
            defaults={"payload": normalized, "generated_at": timezone.now()},
        )
    except Exception:
        logger.exception("Could not persist platform dashboard snapshot %s", key)


def _platform_part_market_report(*, force_refresh=False):
    cache_key = "platform-part-market-report-v3"
    if not force_refresh:
        try:
            cached = cache.get(cache_key)
        except Exception:
            cached = None
        if cached is not None:
            return cached
        persisted = _dashboard_snapshot_get("part_market")
        if persisted is not None:
            try:
                cache.set(cache_key, persisted, 28800)
            except Exception:
                pass
            return persisted
    report = {
        "request_count": 0,
        "open_request_count": 0,
        "offer_count": 0,
        "chat_count": 0,
        "tenant_errors": 0,
        "top_parts": [],
        "active_tenants": [],
    }
    top_parts = Counter()
    orgs = Organization.objects.exclude(schema_name="").filter(metadata__archived_duplicate__isnull=True)
    if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT schema_name FROM information_schema.schemata "
                "WHERE schema_name NOT IN ('information_schema','pg_catalog')"
            )
            available_schemas = {row[0] for row in cursor.fetchall()}
        orgs = orgs.filter(schema_name__in=available_schemas)
    orgs = list(orgs.only("id", "name", "schema_name").order_by("name"))
    if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.vendor == "postgresql":
        from .cross_tenant_metrics import platform_part_market_rows

        fast_rows, missing_count = platform_part_market_rows(orgs)
        organizations_by_id = {row.id: row for row in orgs}
        report["tenant_errors"] += missing_count
        for row in fast_rows:
            organization = organizations_by_id.get(row["organization_id"])
            if organization is None:
                continue
            tenant_request_count = int(row["request_count"] or 0)
            tenant_open_count = int(row["open_request_count"] or 0)
            tenant_offer_count = int(row["offer_count"] or 0)
            tenant_chat_count = int(row["chat_count"] or 0)
            report["request_count"] += tenant_request_count
            report["open_request_count"] += tenant_open_count
            report["offer_count"] += tenant_offer_count
            report["chat_count"] += tenant_chat_count
            for part_name, total in (row.get("top_parts") or {}).items():
                top_parts[part_name] += int(total or 0)
            if tenant_request_count or tenant_offer_count:
                report["active_tenants"].append({
                    "name": organization.name,
                    "requests": tenant_request_count,
                    "open_requests": tenant_open_count,
                    "offers": tenant_offer_count,
                    "chats": tenant_chat_count,
                })
        report["top_parts"] = [{"name": name, "count": count} for name, count in top_parts.most_common(8)]
        report["active_tenants"] = sorted(report["active_tenants"], key=lambda row: (row["open_requests"], row["requests"]), reverse=True)[:8]
        try:
            cache.set(cache_key, report, 28800)
        except Exception:
            pass
        _dashboard_snapshot_set("part_market", report)
        return report
    for org in orgs:
        try:
            with _schema_context_for(operational_schema_for_organization(org)):
                requests = PartRequest.all_objects.filter(organization_id=org.id)
                tenant_request_count = requests.count()
                tenant_open_count = requests.filter(status__in=["open", "quoted"]).count()
                tenant_offer_count = PartOffer.all_objects.filter(organization_id=org.id).count()
                tenant_chat_count = PartRequestChatMessage.all_objects.filter(organization_id=org.id).count()
                report["request_count"] += tenant_request_count
                report["open_request_count"] += tenant_open_count
                report["offer_count"] += tenant_offer_count
                report["chat_count"] += tenant_chat_count
                for row in requests.exclude(part_name="").values("part_name").annotate(total=Count("id")).order_by("-total")[:8]:
                    top_parts[row["part_name"]] += row["total"]
                if tenant_request_count or tenant_offer_count:
                    report["active_tenants"].append(
                        {
                            "name": org.name,
                            "requests": tenant_request_count,
                            "open_requests": tenant_open_count,
                            "offers": tenant_offer_count,
                            "chats": tenant_chat_count,
                        }
                    )
        except Exception:
            report["tenant_errors"] += 1
    report["top_parts"] = [{"name": name, "count": count} for name, count in top_parts.most_common(8)]
    report["active_tenants"] = sorted(report["active_tenants"], key=lambda row: (row["open_requests"], row["requests"]), reverse=True)[:8]
    try:
        cache.set(cache_key, report, 28800)
    except Exception:
        pass
    _dashboard_snapshot_set("part_market", report)
    return report


def _dashboard_city_label(value):
    """Collapse harmless spelling variants before ranking workshop cities."""
    label = normalize_digits(value or "").replace("ي", "ی").replace("ك", "ک").replace("ۀ", "ه")
    label = re.sub(r"[\u200c\u200e\u200f]+", " ", label)
    label = re.sub(r"\s+", " ", label).strip(" ،,ـ-")
    label = re.sub(r"^(?:شهرستان|شهر)\s+", "", label).strip()
    return label


def _platform_operational_report(*, force_refresh=False):
    """Aggregate operational health across tenant schemas with a short cache.

    A single broken tenant must never make the platform dashboard unavailable.
    """
    cache_key = "platform-operational-report-v10"
    if not force_refresh:
        try:
            cached = cache.get(cache_key)
        except Exception:
            cached = None
        if cached is not None:
            return cached
        # Never recompute the cross-tenant report in an interactive request.
        # On the production dataset that work can take about ten minutes and
        # made the first superadmin dashboard request appear to hang whenever
        # the 15-minute freshness window elapsed.  The analytics worker owns
        # refreshes; the UI serves the last durable snapshot in the meantime.
        persisted = _dashboard_snapshot_get("operational")
        if persisted is not None:
            try:
                cache.set(cache_key, persisted, 900)
            except Exception:
                pass
            return persisted

    now = timezone.now()
    since_day = now - timedelta(hours=24)
    since_three_days = now - timedelta(days=3)
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    try:
        import jdatetime

        jalali_today = jdatetime.date.fromgregorian(date=today)
        month_start = jdatetime.date(jalali_today.year, jalali_today.month, 1).togregorian()
        previous_jalali_year = jalali_today.year if jalali_today.month > 1 else jalali_today.year - 1
        previous_jalali_month = jalali_today.month - 1 if jalali_today.month > 1 else 12
        previous_month_start = jdatetime.date(previous_jalali_year, previous_jalali_month, 1).togregorian()
        previous_month_end = month_start - timedelta(days=1)
    except (ImportError, ValueError):
        month_start = today.replace(day=1)
        previous_month_end = month_start - timedelta(days=1)
        previous_month_start = previous_month_end.replace(day=1)
    chart_dates = [today - timedelta(days=offset) for offset in range(6, -1, -1)]
    report = {
        "receptions_total": 0,
        "repair_open": 0,
        "repair_created_24h": 0,
        "receptions_today": 0,
        "receptions_yesterday": 0,
        "receptions_previous_month": 0,
        "receptions_current_month": 0,
        "successful_current_month": 0,
        "failed_current_month": 0,
        "unclassified_city_receptions": 0,
        "online_visible_3d": 0,
        "online_open": 0,
        "online_offers_3d": 0,
        "sms_queued": 0,
        "sms_failed": 0,
        "chat_messages_24h": 0,
        "active_stolen_count": 0,
        "tenant_errors": 0,
        "tenant_rows": [],
        "daily_receptions": {date_value: 0 for date_value in chart_dates},
        "status_counts": Counter(),
    }
    city_counts = Counter()
    brand_issue_counts = Counter()
    all_tenant_rows = []
    open_repair_statuses = ["received", "waiting_coordination", "waiting_part", "checking", "repairing", "done"]
    available_schemas = None
    if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT schema_name FROM information_schema.schemata "
                "WHERE schema_name NOT IN ('information_schema','pg_catalog')"
            )
            available_schemas = {row[0] for row in cursor.fetchall()}
    organizations = Organization.objects.exclude(schema_name="").filter(metadata__archived_duplicate__isnull=True)
    if available_schemas is not None:
        organizations = organizations.filter(schema_name__in=available_schemas)
    organizations = list(organizations.only("id", "name", "schema_name", "status", "city").order_by("name"))
    fast_rows_by_id = {}
    fast_cross_tenant_mode = bool(
        getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.vendor == "postgresql"
    )
    if fast_cross_tenant_mode:
        from .cross_tenant_metrics import platform_operational_rows

        fast_rows, missing_count = platform_operational_rows(
            organizations,
            now=now,
            since_day=since_day,
            since_three_days=since_three_days,
            today=today,
            yesterday=yesterday,
            previous_month_start=previous_month_start,
            previous_month_end=previous_month_end,
            month_start=month_start,
            chart_start=chart_dates[0],
        )
        fast_rows_by_id = {int(row["organization_id"]): row for row in fast_rows}
        report["tenant_errors"] += missing_count
    for organization in organizations:
        try:
            # The batch query has already read the explicitly validated tenant
            # schema. Calling the legacy schema resolver here would rescan the
            # default and tenant ledgers for every organization (4+ queries per
            # row) and turn a dashboard request into an N+1 workload.
            operational_schema = (
                organization.schema_name
                if fast_cross_tenant_mode
                else operational_schema_for_organization(organization)
            )
            fast = fast_rows_by_id.get(organization.id)
            if fast is not None:
                tenant = {
                    "id": organization.id,
                    "name": organization.name,
                    "status": organization.status,
                    "schema": operational_schema,
                    "repair_open": int(fast["repair_open"] or 0),
                    "repair_total": int(fast["repair_total"] or 0),
                    "repair_today": int(fast["repair_today"] or 0),
                    "repair_month": int(fast["repair_month"] or 0),
                    "online_open": int(fast["online_open"] or 0),
                    "sms_failed": int(fast["sms_failed"] or 0),
                    "chat_24h": int(fast["chat_24h"] or 0),
                }
                report["repair_open"] += tenant["repair_open"]
                report["receptions_total"] += tenant["repair_total"]
                report["receptions_today"] += tenant["repair_today"]
                report["receptions_yesterday"] += int(fast["repair_yesterday"] or 0)
                report["receptions_previous_month"] += int(fast["repair_previous_month"] or 0)
                report["receptions_current_month"] += tenant["repair_month"]
                report["successful_current_month"] += int(fast["successful_month"] or 0)
                report["failed_current_month"] += int(fast["failed_month"] or 0)
                report["repair_created_24h"] += int(fast["repair_created_24h"] or 0)
                report["online_visible_3d"] += int(fast["online_visible_3d"] or 0)
                report["online_open"] += tenant["online_open"]
                report["online_offers_3d"] += int(fast["online_offers_3d"] or 0)
                report["sms_queued"] += int(fast["sms_queued"] or 0)
                report["sms_failed"] += tenant["sms_failed"]
                report["chat_messages_24h"] += tenant["chat_24h"]
                report["active_stolen_count"] += int(fast["active_stolen_count"] or 0)
                workshop_city = _dashboard_city_label(fast.get("workshop_city") or organization.city)
                if workshop_city:
                    city_counts[workshop_city] += tenant["repair_month"]
                else:
                    report["unclassified_city_receptions"] += tenant["repair_month"]
                daily_counts = fast.get("daily_counts") or {}
                for date_value in chart_dates:
                    report["daily_receptions"][date_value] += int(daily_counts.get(date_value.isoformat(), 0) or 0)
                for status, total in (fast.get("status_counts") or {}).items():
                    report["status_counts"][status] += int(total or 0)
                for brand_name, total in (fast.get("brand_issue_counts") or {}).items():
                    brand_issue_counts[_dashboard_city_label(brand_name) or "نامشخص"] += int(total or 0)
                all_tenant_rows.append(tenant)
                report["tenant_rows"].append(tenant)
                continue
            # PostgreSQL schemas that do not contain the complete operational
            # table set were already counted by ``platform_operational_rows``.
            # Querying each incomplete/legacy schema again would add thousands
            # of failing ORM queries to the cold dashboard request.
            if fast_cross_tenant_mode:
                continue
            with _schema_context_for(operational_schema):
                repairs = Repair.all_objects.filter(organization_id=organization.id)
                online_leads = OnlineRepairLead.all_objects.filter(organization_id=organization.id)
                repair_notifications = RepairNotification.all_objects.filter(organization_id=organization.id)
                chat_messages = PartRequestChatMessage.all_objects.filter(organization_id=organization.id)
                repair_counts = repairs.aggregate(
                    total=Count("id"),
                    open=Count("id", filter=Q(status__in=open_repair_statuses)),
                    created_24h=Count("id", filter=Q(created_at__gte=since_day)),
                    today=Count("id", filter=Q(created_at__date=today)),
                    yesterday=Count("id", filter=Q(created_at__date=yesterday)),
                    previous_month=Count("id", filter=Q(created_at__date__gte=previous_month_start, created_at__date__lte=previous_month_end)),
                    current_month=Count("id", filter=Q(created_at__date__gte=month_start)),
                    successful_month=Count("id", filter=Q(created_at__date__gte=month_start, repair_result="success")),
                    failed_month=Count("id", filter=Q(created_at__date__gte=month_start, repair_result="failed")),
                )
                online_counts = online_leads.aggregate(
                    visible_3d=Count("id", filter=Q(created_at__gte=since_three_days)),
                    open=Count(
                        "id",
                        filter=Q(
                            status__in=["proposal_open", "priced", "customer_notified", "matched"],
                            created_at__gte=since_three_days,
                        ),
                    ),
                )
                notification_counts = repair_notifications.aggregate(
                    queued=Count("id", filter=Q(channel="sms", delivery_status="queued")),
                    failed=Count("id", filter=Q(channel="sms", delivery_status="failed")),
                )
                tenant = {
                    "id": organization.id,
                    "name": organization.name,
                    "status": organization.status,
                    "schema": operational_schema,
                    "repair_open": repair_counts["open"] or 0,
                    "repair_total": repair_counts["total"] or 0,
                    "repair_today": repair_counts["today"] or 0,
                    "repair_month": repair_counts["current_month"] or 0,
                    "online_open": online_counts["open"] or 0,
                    "sms_failed": notification_counts["failed"] or 0,
                    "chat_24h": chat_messages.filter(created_at__gte=since_day).count(),
                }
                report["repair_open"] += tenant["repair_open"]
                report["receptions_total"] += tenant["repair_total"]
                report["receptions_today"] += repair_counts["today"] or 0
                report["receptions_yesterday"] += repair_counts["yesterday"] or 0
                report["receptions_previous_month"] += repair_counts["previous_month"] or 0
                report["receptions_current_month"] += repair_counts["current_month"] or 0
                report["successful_current_month"] += repair_counts["successful_month"] or 0
                report["failed_current_month"] += repair_counts["failed_month"] or 0
                report["repair_created_24h"] += repair_counts["created_24h"] or 0
                report["online_visible_3d"] += online_counts["visible_3d"] or 0
                report["online_open"] += tenant["online_open"]
                report["online_offers_3d"] += OnlineRepairOffer.objects.filter(
                    workshop_id=organization.id,
                    created_at__gte=since_three_days,
                ).count()
                report["sms_queued"] += notification_counts["queued"] or 0
                report["sms_failed"] += tenant["sms_failed"]
                report["chat_messages_24h"] += tenant["chat_24h"]
                report["active_stolen_count"] += ImeiReport.objects.filter(
                    report_type=ImeiReport.THEFT, is_active=True
                ).count() + ImeiTheftSighting.objects.filter(status="open").count()
                # Geographic concentration uses workshop location, not customer location.
                try:
                    profile_city = WorkshopProfile.objects.filter(organization_id=organization.id).exclude(city="").values_list("city", flat=True).first()
                except Exception:
                    profile_city = ""
                workshop_city = _dashboard_city_label(organization.city or profile_city)
                if workshop_city:
                    city_counts[workshop_city] += int(repair_counts["current_month"] or 0)
                else:
                    report["unclassified_city_receptions"] += int(repair_counts["current_month"] or 0)
                for daily_row in repairs.filter(created_at__date__gte=chart_dates[0]).values("created_at__date").annotate(total=Count("id")):
                    if daily_row["created_at__date"] in report["daily_receptions"]:
                        report["daily_receptions"][daily_row["created_at__date"]] += daily_row["total"]
                for status_row in repairs.values("status").annotate(total=Count("id")):
                    report["status_counts"][status_row["status"]] += status_row["total"]
                brand_rows = list(
                    RepairIssueCost.all_objects.filter(organization_id=organization.id)
                    .values("repair__device__brand")
                    .annotate(total=Count("id"))
                )
                if brand_rows:
                    for brand_row in brand_rows:
                        brand_name = _dashboard_city_label(brand_row.get("repair__device__brand")) or "نامشخص"
                        brand_issue_counts[brand_name] += brand_row["total"]
                else:
                    # Local/legacy fallback: keep the superadmin chart useful even before
                    # normalized issue-cost rows are rebuilt for an imported workshop.
                    for brand_row in (
                        Repair.all_objects.filter(organization_id=organization.id)
                        .values("device__brand")
                        .annotate(total=Count("id"))
                    ):
                        brand_name = _dashboard_city_label(brand_row.get("device__brand")) or "نامشخص"
                        brand_issue_counts[brand_name] += brand_row["total"]
                all_tenant_rows.append(tenant)
                report["tenant_rows"].append(tenant)
        except Exception:
            report["tenant_errors"] += 1

    report["tenant_rows"] = sorted(
        report["tenant_rows"],
        key=lambda row: (
            bool(row["sms_failed"] or row["online_open"]),
            row["sms_failed"],
            row["repair_today"],
            row["repair_month"],
            row["repair_open"],
        ),
        reverse=True,
    )[:12]
    daily_max = max(report["daily_receptions"].values(), default=1) or 1
    report["daily_receptions"] = [
        {"date": date_value, "total": total, "percent": max(4, round((total / daily_max) * 100)) if total else 2}
        for date_value, total in report["daily_receptions"].items()
    ]
    status_labels = dict(Repair.STATUS)
    status_colors = ["#4f46e5", "#0891b2", "#d97706", "#16a34a", "#dc2626", "#7c3aed", "#475569"]
    status_total = sum(report["status_counts"].values()) or 1
    report["status_distribution"] = [
        {"status": status, "label": status_labels.get(status, status), "total": total, "percent": round((total / status_total) * 100, 1), "color": status_colors[index % len(status_colors)]}
        for index, (status, total) in enumerate(report["status_counts"].most_common(7))
    ]
    report.pop("status_counts", None)
    report["top_cities"] = [{"name": name, "total": total} for name, total in city_counts.most_common(3)]
    max_city = max([row["total"] for row in report["top_cities"]], default=1) or 1
    for row in report["top_cities"]:
        row["percent"] = max(6, round((row["total"] / max_city) * 100))
    report["top_tenants"] = sorted(all_tenant_rows, key=lambda row: (row["repair_month"], row["repair_today"]), reverse=True)[:6]
    max_tenant = max([row["repair_month"] for row in report["top_tenants"]], default=1) or 1
    for row in report["top_tenants"]:
        row["percent"] = max(4, round((row["repair_month"] / max_tenant) * 100)) if row["repair_month"] else 2
    report["success_rate_current_month"] = round((report["successful_current_month"] / report["receptions_current_month"]) * 100) if report["receptions_current_month"] else 0
    brand_colors = ["#4f46e5", "#0891b2", "#16a34a", "#f59e0b", "#dc2626", "#7c3aed", "#475569", "#0f766e"]
    brand_total = sum(brand_issue_counts.values()) or 0
    report["brand_issue_distribution"] = []
    gradient_parts = []
    cursor = 0.0
    for index, (name, total) in enumerate(brand_issue_counts.most_common(8)):
        percent = round((total / brand_total) * 100, 1) if brand_total else 0
        color = brand_colors[index % len(brand_colors)]
        end = cursor + percent
        gradient_parts.append(f"{color} {cursor:.1f}% {end:.1f}%")
        report["brand_issue_distribution"].append({"name": name, "total": total, "percent": percent, "color": color})
        cursor = end
    report["brand_issue_total"] = brand_total
    report["brand_issue_gradient"] = ",".join(gradient_parts) or "#e2e8f0 0 100%"
    report["open_tickets"] = SupportTicket.objects.filter(
        status__in=[SupportTicket.STATUS_OPEN, SupportTicket.STATUS_PENDING_ADMIN]
    ).count()
    report["urgent_tickets"] = SupportTicket.objects.filter(
        priority="urgent",
        status__in=[SupportTicket.STATUS_OPEN, SupportTicket.STATUS_PENDING_ADMIN],
    ).count()
    report["pending_invoices"] = SaasPurchaseInvoice.objects.filter(status="pending_payment").count()
    report["generated_at"] = now
    try:
        cache.set(cache_key, report, 900)
    except Exception:
        pass
    _dashboard_snapshot_set("operational", report)
    return report


def compact_search_value(value):
    value = normalize_digits(value or "").replace("ي", "ی").replace("ك", "ک").casefold()
    return re.sub(r"[\s\u200c\-_./]+", "", value)


def compact_db_expression(field_name):
    expression = F(field_name)
    for token in (" ", "\u200c", "-", "_", "/", "."):
        expression = Replace(expression, Value(token), Value(""))
    return expression


def _platform_financial_report():
    cache_key = "platform-financial-report-v2"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    today = timezone.localdate()
    month_start = today.replace(day=1)
    totals = {"sales": Decimal("0"), "costs": Decimal("0"), "profit": Decimal("0"), "repairs": 0}
    settled = SaasPurchaseInvoice.objects.filter(
        status__in=["paid", "manual_approved"],
        kind__in=["module", "module_bundle", "annual_panel"],
    ).filter(
        Q(paid_at__date__gte=month_start)
        | Q(approved_at__date__gte=month_start)
        | Q(paid_at__isnull=True, approved_at__isnull=True, created_at__date__gte=month_start)
    )
    kind_labels = dict(SaasPurchaseInvoice.KIND_CHOICES)
    rows = list(
        settled.values("kind", "title")
        .annotate(
            sales=Sum("amount_toman"),
            costs=Sum("tax_amount_toman"),
            profit=Sum("subtotal_toman"),
            repairs=Count("id"),
        )
        .order_by("-sales", "title")
    )
    for row in rows:
        row["name"] = row.pop("title")
        row["type"] = kind_labels.get(row["kind"], row["kind"])
        row["sales"] = row["sales"] or Decimal("0")
        row["costs"] = row["costs"] or Decimal("0")
        row["profit"] = row["profit"] or Decimal("0")
        row["margin"] = round((row["profit"] / row["sales"]) * 100, 1) if row["sales"] else Decimal("0")
        totals["sales"] += row["sales"]
        totals["costs"] += row["costs"]
        totals["profit"] += row["profit"]
        totals["repairs"] += row["repairs"]
    rows.sort(key=lambda row: row["sales"], reverse=True)
    totals["margin"] = round((totals["profit"] / totals["sales"]) * 100, 1) if totals["sales"] else Decimal("0")
    report = {"rows": rows, "totals": totals, "month_start": month_start}
    cache.set(cache_key, report, 60)
    return report

GATEWAY_META = {
    "sep": {"short": "سپ", "requires": "Terminal ID", "supports_sandbox": False, "docs_url": "https://www.sep.ir/راهنما-و-مستندات-فنی"},
    "zarinpal": {"short": "زرین‌پال", "requires": "Merchant ID", "supports_sandbox": True, "docs_url": "https://www.zarinpal.com/docs/paymentGateway/"},
    "zibal": {"short": "زیبال", "requires": "Merchant", "supports_sandbox": True, "docs_url": "https://help.zibal.ir/ipg/"},
    "mellat": {"short": "ملت", "requires": "Terminal ID + Username + Password", "supports_sandbox": False, "docs_url": "https://www.bankmellat.ir/"},
    "sadad": {"short": "سداد", "requires": "Merchant ID + Terminal ID + Transaction Key", "supports_sandbox": False, "docs_url": "https://mmp.sadadpsp.ir/"},
}


def positive_money(value):
    raw = normalize_digits(value or "")
    raw = re.sub(r"[^0-9.]", "", raw)
    if not raw:
        return Decimal("0")
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        return Decimal("0")
    return amount if amount > 0 else Decimal("0")


SAAS_PUBLIC_ROLE_CHOICES = [
    ("individual", "کاربر عادی"),
    ("workshop_owner", "تعمیرگاه"),
    ("supplier", "تأمین‌کننده"),
    ("warranty_company", "شرکت گارانتی‌کننده"),
    ("courier", "پیک"),
]
SAAS_PUBLIC_ROLE_VALUES = {value for value, _label in SAAS_PUBLIC_ROLE_CHOICES}
SAAS_BUSINESS_ROLE_VALUES = {"workshop_owner", "supplier", "warranty_company", "courier"}
USERNAME_RE = re.compile(r"^[a-z][a-z0-9._-]{3,29}$")
USER_AVATAR_COLORS = ["#2563eb", "#16a34a", "#dc2626", "#9333ea", "#ea580c", "#0891b2", "#be123c", "#4f46e5"]
USER_ROLE_ICONS = {
    "individual": "user-round",
    "technician": "settings-2",
    "workshop_owner": "store",
    "supplier": "package-search",
    "warranty_company": "shield-check",
    "courier": "bike",
    "workshop_staff": "user-cog",
    "platform_admin": "crown",
}


def client_ip(request):
    forwarded = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    return forwarded or request.META.get("REMOTE_ADDR") or None


def normalize_english_username(value):
    return (value or "").strip().lower()


def valid_english_username(value):
    return bool(USERNAME_RE.fullmatch(value or ""))


def user_avatar_meta(user):
    role = "platform_admin" if getattr(user, "is_superuser", False) else getattr(getattr(user, "profile_safe", None), "public_role", "individual")
    digest = hashlib.sha256((getattr(user, "username", "") or str(getattr(user, "pk", ""))).encode("utf-8", "ignore")).hexdigest()
    color = USER_AVATAR_COLORS[int(digest[:2], 16) % len(USER_AVATAR_COLORS)]
    return {"color": color, "icon": USER_ROLE_ICONS.get(role, "user-round")}


def province_city_context():
    return province_city_choices()


def parse_jalali_datetime(date_value, time_value="00:00"):
    """Parse a Jalali date and local clock value into an aware datetime."""
    date_value = normalize_digits(date_value or "").strip().replace("-", "/")
    time_value = normalize_digits(time_value or "00:00").strip()
    if not date_value:
        return None
    try:
        import jdatetime

        year, month, day = [int(part) for part in date_value.split("/")]
        hour, minute = [int(part) for part in time_value.split(":")[:2]]
        gregorian_date = jdatetime.date(year, month, day).togregorian()
        naive_value = datetime.combine(gregorian_date, time(hour=hour, minute=minute))
        return timezone.make_aware(naive_value, timezone.get_current_timezone())
    except (ImportError, TypeError, ValueError):
        raise ValidationError("تاریخ یا ساعت واردشده معتبر نیست.")


def platform_ads_context(now=None, limit=80):
    now = now or timezone.now()
    live_ads = PlatformAdvertisement.objects.filter(is_active=True, starts_at__lte=now).filter(
        Q(ends_at__isnull=True) | Q(ends_at__gte=now)
    )
    ads = PlatformAdvertisement.objects.annotate(click_count=Count("clicks")).order_by("-priority", "-created_at")[:limit]
    clicks = PlatformAdvertisementClick.objects.select_related("advertisement")
    daypart_labels = dict(PlatformAdvertisementClick.DAYPART_CHOICES)
    return {
        "dashboard_ads": ads,
        "live_ad_count": live_ads.count(),
        "total_ad_count": PlatformAdvertisement.objects.count(),
        "total_ad_clicks": clicks.count(),
        "workshop_ad_count": PlatformAdvertisement.objects.filter(target__in=["workshop", "all"]).count(),
        "supplier_ad_count": PlatformAdvertisement.objects.filter(target__in=["supplier", "all"]).count(),
        "top_ad_provinces": clicks.exclude(province="").values("province").annotate(total=Count("id")).order_by("-total", "province")[:8],
        "top_ad_cities": clicks.exclude(city="").values("city", "province").annotate(total=Count("id")).order_by("-total", "city")[:8],
        "ad_daypart_rows": [
            {**row, "label": daypart_labels.get(row["daypart"], row["daypart"])}
            for row in clicks.values("daypart").annotate(total=Count("id")).order_by("-total")
        ],
        "ad_target_choices": PlatformAdvertisement.TARGET_CHOICES,
        "ad_display_page_choices": PlatformAdvertisement.DISPLAY_PAGE_CHOICES,
    }


def normalize_ad_cta_url(value):
    url = (value or "").strip()
    if not url:
        return ""
    if url.startswith("/") or re.match(r"^https?://", url, re.IGNORECASE):
        return url
    if "." in url and not re.search(r"\s", url):
        return "https://" + url
    return "/" + url.lstrip("/")


def ad_daypart_for_hour(hour):
    if 5 <= hour <= 11:
        return "morning"
    if 12 <= hour <= 15:
        return "afternoon"
    if 16 <= hour <= 20:
        return "evening"
    return "night"


def handle_platform_ad_post(request, redirect_name):
    action = request.POST.get("action")
    if action == "save_ad":
        ad_id = request.POST.get("ad_id")
        ad = get_object_or_404(PlatformAdvertisement, pk=ad_id) if ad_id else PlatformAdvertisement(created_by=request.user)
        ad.title = (request.POST.get("ad_title") or "").strip()
        ad.body = (request.POST.get("ad_body") or "").strip()
        uploaded_image = request.FILES.get("ad_image")
        remove_image = request.POST.get("remove_ad_image") == "1"
        if uploaded_image:
            upload_error = validate_image_upload(uploaded_image, max_bytes=3 * 1024 * 1024)
            if upload_error:
                messages.error(request, upload_error)
                return redirect(redirect_name)
            if ad.image:
                ad.image.delete(save=False)
            ad.image = uploaded_image
        elif remove_image and ad.image:
            ad.image.delete(save=False)
            ad.image = None
        ad.cta_text = (request.POST.get("ad_cta_text") or "").strip()
        ad.cta_url = normalize_ad_cta_url(request.POST.get("ad_cta_url"))
        ad.target = request.POST.get("ad_target") or "workshop"
        ad.display_page = request.POST.get("ad_display_page") or "dashboard"
        try:
            ad.priority = max(int(normalize_digits(request.POST.get("ad_priority") or 0)), 0)
        except ValueError:
            ad.priority = 0
        try:
            ad.dismiss_after_seconds = min(max(int(normalize_digits(request.POST.get("ad_dismiss_after_seconds") or 10)), 3), 120)
        except ValueError:
            ad.dismiss_after_seconds = 10
        ad.is_active = request.POST.get("ad_is_active") == "on"
        starts_at_raw = (request.POST.get("ad_starts_at_jalali") or "").strip()
        ends_at_raw = (request.POST.get("ad_ends_at_jalali") or "").strip()
        try:
            starts_at = parse_jalali_datetime(starts_at_raw, request.POST.get("ad_starts_at_time") or "00:00")
            ends_at = parse_jalali_datetime(ends_at_raw, request.POST.get("ad_ends_at_time") or "23:59")
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect(redirect_name)
        ad.starts_at = starts_at or (ad.starts_at if ad.pk else timezone.now())
        ad.ends_at = ends_at
        if ad.ends_at and ad.ends_at <= ad.starts_at:
            messages.error(request, "زمان پایان تبلیغ باید بعد از زمان شروع باشد.")
        elif ad.target not in {value for value, _label in PlatformAdvertisement.TARGET_CHOICES}:
            messages.error(request, "هدف نمایش تبلیغ معتبر نیست.")
        elif ad.display_page not in {value for value, _label in PlatformAdvertisement.DISPLAY_PAGE_CHOICES}:
            messages.error(request, "صفحه نمایش تبلیغ معتبر نیست.")
        elif not ad.title or not ad.body:
            messages.error(request, "عنوان و متن تبلیغ الزامی است.")
        else:
            ad.save()
            PlatformAuditLog.objects.create(
                actor=request.user,
                action="advertisement_updated" if ad_id else "advertisement_created",
                description=f"تبلیغ پنل {ad.title} ذخیره شد.",
                ip_address=client_ip(request),
            )
            messages.success(request, "تبلیغ پنل ذخیره شد.")
        return redirect(redirect_name)
    if action == "toggle_ad":
        ad = get_object_or_404(PlatformAdvertisement, pk=request.POST.get("ad_id"))
        ad.is_active = not ad.is_active
        ad.save(update_fields=["is_active", "updated_at"])
        messages.success(request, "وضعیت تبلیغ تغییر کرد.")
        return redirect(redirect_name)
    if action == "disable_all_ads":
        updated = PlatformAdvertisement.objects.filter(is_active=True).update(is_active=False, updated_at=timezone.now())
        PlatformAuditLog.objects.create(
            actor=request.user,
            action="advertisement_updated",
            description=f"همه تبلیغات فعال غیرفعال شدند. تعداد: {updated}",
            ip_address=client_ip(request),
        )
        messages.warning(request, "همه تبلیغات فعال پنل غیرفعال شدند.")
        return redirect(redirect_name)
    return None


def valid_province_city(province_name, city_name):
    return valid_iran_location(province_name, city_name)


def supplier_organization_for_user(user, create_if_missing=False):
    """Return the supplier SaaS organization for a supplier account.

    The supplier panel is not a workshop panel. This helper keeps the supplier
    catalogue tied to a supplier organization even for legacy accounts that only
    have a PartSeller row and no SaaS membership yet.
    """
    if not getattr(user, "is_authenticated", False):
        return None
    profile = getattr(user, "saas_profile", None)
    try:
        from repairs.models import PartSeller
        seller = PartSeller.objects.filter(user=user, is_active=True).order_by("-updated_at", "-id").first()
    except Exception:
        seller = None
    if not seller and not (profile and profile.public_role == "supplier"):
        return None
    return business_organization_for_user(
        user, Organization.TYPE_SUPPLIER, create_if_missing=create_if_missing
    )

def parse_toman(value, default=Decimal("0")):
    cleaned = "".join(ch for ch in normalize_digits(value or "") if ch.isdigit() or ch == ".")
    if not cleaned:
        return default
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return default


def _parse_local_datetime(value):
    value = normalize_digits(value or "").strip()
    if not value:
        return None
    # Super-admin forms use the Persian calendar. Keep ISO support for old
    # clients/API calls, but interpret 13xx/14xx slash dates as Jalali.
    jalali_match = re.fullmatch(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})(?:[ T](\d{1,2}):(\d{2}))?", value)
    if jalali_match and int(jalali_match.group(1)) < 1700:
        try:
            import jdatetime
            jy, jm, jd = (int(jalali_match.group(i)) for i in (1, 2, 3))
            hour = int(jalali_match.group(4) or 0)
            minute = int(jalali_match.group(5) or 0)
            parsed = jdatetime.datetime(jy, jm, jd, hour, minute).togregorian()
        except (ImportError, ValueError) as exc:
            raise ValidationError("تاریخ و ساعت شمسی کد تخفیف معتبر نیست.") from exc
    else:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValidationError("تاریخ و ساعت کد تخفیف معتبر نیست.") from exc
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def commerce_adjustment_from_request(request, subtotal, purchase_scope, organization):
    """Validate coupon/referral inputs and return immutable invoice snapshots.

    Referral ownership is persistent: a code captured at signup remains attached
    to the account and is automatically credited on later purchases/renewals.
    Older accounts may bind a referrer on their first purchase for backwards
    compatibility; afterwards the relationship cannot be switched from checkout.
    """
    subtotal = max(Decimal(subtotal or 0), Decimal("0"))
    coupon = None
    discount_amount = Decimal("0")
    coupon_code = (request.POST.get("discount_code") or "").strip().upper()
    if coupon_code:
        coupon = DiscountCode.objects.filter(code__iexact=coupon_code).first()
        if not coupon:
            raise ValidationError("کد تخفیف پیدا نشد.")
        discount_amount = coupon.amount_for(subtotal, purchase_scope)
        if discount_amount <= 0:
            raise ValidationError("کد تخفیف برای این خرید معتبر، فعال یا در بازه زمانی مجاز نیست.")

    setting = ReferralProgramSetting.current()
    profile = getattr(request.user, "saas_profile", None)
    referrer = getattr(profile, "referred_by", None) if profile else None
    typed_code = normalize_english_username(request.POST.get("referral_code") or "")

    if referrer and typed_code and typed_code.casefold() != referrer.username.casefold():
        raise ValidationError("معرف این حساب هنگام ثبت‌نام مشخص شده و از صفحه خرید قابل تغییر نیست.")

    if not referrer and typed_code:
        candidate = User.objects.filter(username__iexact=typed_code, is_active=True, is_superuser=False).first()
        if not setting.is_active:
            raise ValidationError("برنامه معرفی در حال حاضر فعال نیست.")
        if not candidate:
            raise ValidationError("کد معرف معتبر نیست؛ کد معرف همان username کاربر است.")
        if candidate.pk in {request.user.pk, getattr(organization, "owner_id", None)}:
            raise ValidationError("استفاده از کد معرف خود کاربر یا مالک همین کسب‌وکار مجاز نیست.")
        referrer = candidate
        if profile:
            profile.referred_by = candidate
            profile.referred_at = profile.referred_at or timezone.now()
            metadata = dict(profile.metadata or {})
            metadata.setdefault("signup_referral_username", candidate.username)
            profile.metadata = metadata
            profile.save(update_fields=["referred_by", "referred_at", "metadata", "updated_at"])

    referral_reward = Decimal("0")
    if referrer and setting.is_active:
        net_amount = max(subtotal - discount_amount, Decimal("0"))
        referral_reward = (
            net_amount * Decimal(setting.reward_percent or 0) / Decimal("100")
        ).quantize(Decimal("1"))

    return {
        "subtotal_toman": subtotal,
        "discount_code": coupon,
        "discount_amount_toman": discount_amount,
        "amount_toman": max(subtotal - discount_amount, Decimal("0")),
        "referral_user": referrer,
        "referral_reward_toman": referral_reward,
    }



# SaaS purchase payments ----------------------------------------------------

def _public_absolute_url(path, request=None):
    base = (
        getattr(settings, "PAYMENT_PUBLIC_SITE_URL", "")
        or getattr(settings, "PUBLIC_SITE_URL", "")
        or ""
    ).strip().rstrip("/")
    if base:
        return f"{base}/{str(path).lstrip('/')}"
    if request is not None:
        return request.build_absolute_uri(path)
    return path


def _zarinpal_error_message(error):
    if isinstance(error, dict):
        try:
            code = int(str(error.get("code", 0)).replace("−", "-"))
        except (TypeError, ValueError):
            code = 0
        if code == -14:
            public_domain = getattr(settings, "PUBLIC_DOMAIN", "") or "دامنه اصلی سایت"
            return (f"دامنه callback با دامنه ثبت‌شده ترمینال زرین‌پال یکسان نیست. "
                    f"دامنه ترمینال را روی {public_domain} ثبت کنید؛ آدرس بازگشت باید با "
                    f"{_public_absolute_url('/')} شروع شود.")
        return str(error.get("message") or error)
    return str(error or "پاسخ نامعتبر از زرین‌پال")


def _gateway_display_name(gateway_code):
    return dict(PaymentGatewaySetting.GATEWAY_CHOICES).get(gateway_code or "", "درگاه پرداخت")


def _gateway_post_json(url, payload, timeout=20, *, headers=None):
    request_headers = {"Accept": "application/json", "Content-Type": "application/json"}
    request_headers.update(headers or {})
    request = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=request_headers,
        method="POST",
    )
    try:
        with urlopen(request, timeout=max(int(timeout or 20), 5)) as response:
            body = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            return {"errors": {"message": body or str(exc)}}
    except (URLError, TimeoutError) as exc:
        return {"errors": {"message": str(exc)}}
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return {"errors": {"message": body}}


def _activate_saas_invoice(
    invoice,
    *,
    paid_by=None,
    gateway_note="",
    settled_status="paid",
    audit_action="module_purchased",
    audit_description="",
):
    """Settle an invoice and idempotently apply its commercial entitlement."""
    public_schema = getattr(settings, "PUBLIC_SCHEMA_NAME", "public")
    current_schema = getattr(connection, "schema_name", public_schema)
    if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and current_schema != public_schema:
        with _public_schema_context():
            public_invoice = SaasPurchaseInvoice.objects.select_related(
                "organization", "module", "plan", "purchased_by", "discount_code", "referral_user"
            ).prefetch_related("items__module").get(pk=invoice.pk)
            return _activate_saas_invoice(
                public_invoice, paid_by=paid_by, gateway_note=gateway_note,
                settled_status=settled_status, audit_action=audit_action, audit_description=audit_description,
            )
    now = timezone.now()
    already_settled = invoice.status in {"paid", "manual_approved"} and bool(invoice.paid_at)
    if not already_settled:
        invoice.status = settled_status
        invoice.paid_at = invoice.paid_at or now
        update_fields = ["status", "paid_at", "note", "updated_at"]
        if settled_status == "manual_approved":
            if paid_by and not invoice.approved_by_id:
                invoice.approved_by = paid_by
            if not invoice.approved_at:
                invoice.approved_at = now
            update_fields.extend(["approved_by", "approved_at"])
        if gateway_note:
            invoice.note = "\n".join(x for x in [invoice.note, gateway_note] if x)
        invoice.save(update_fields=update_fields)

    marker = f"فاکتور SaaS #{invoice.id}"
    module_lines = []
    if invoice.kind == "module" and invoice.module_id:
        module_lines = [(invoice.module, Decimal(invoice.amount_toman or 0))]
    elif invoice.kind == "module_bundle":
        invoice_subtotal = Decimal(invoice.subtotal_toman or 0)
        invoice_net = Decimal(invoice.amount_toman or 0)
        ratio = invoice_net / invoice_subtotal if invoice_subtotal > 0 else Decimal("0")
        module_lines = [
            (line.module, (Decimal(line.amount_toman or 0) * ratio).quantize(Decimal("1")))
            for line in invoice.items.select_related("module").all()
        ]
    for module, line_amount in module_lines:
        current = OrganizationModuleSubscription.objects.filter(organization=invoice.organization, module=module).first()
        entitlement_exists = bool(current and marker in (current.note or ""))
        if already_settled and entitlement_exists:
            continue
        paid_at = invoice.paid_at or now
        if current:
            extension_base = current.ends_at if current.ends_at and current.ends_at > paid_at else paid_at
            if not current.ends_at or current.ends_at <= paid_at:
                current.starts_at = paid_at
            current.status = "active"
            current.ends_at = add_months(extension_base, 12)
            current.amount_toman = line_amount
            current.purchased_by = invoice.purchased_by or paid_by
            current.note = "\n".join(part for part in [current.note, f"تمدید سالانه {module.name} با {marker}"] if part)[-2000:]
            current.save(update_fields=["status", "starts_at", "ends_at", "amount_toman", "purchased_by", "note", "updated_at"])
        else:
            OrganizationModuleSubscription.objects.create(
                organization=invoice.organization, module=module, status="active", starts_at=paid_at,
                ends_at=add_months(paid_at, 12), amount_toman=line_amount,
                purchased_by=invoice.purchased_by or paid_by, note=f"اشتراک سالانه {module.name} با {marker}",
            )
    if module_lines:
        pass
    if invoice.kind == "annual_panel" and invoice.plan_id:
        entitlement = Subscription.objects.filter(
            organization=invoice.organization,
            note=f"فعال‌سازی خودکار با پرداخت {marker}",
        ).first()
        if not (already_settled and entitlement):
            # پایان اشتراک رایگان/قبلی ضروری است؛ در غیر این صورت اشتراک رایگان
            # در داشبورد جلوتر از پلن خریداری‌شده نمایش داده می‌شود.
            starts_at = invoice.paid_at or now
            Subscription.objects.filter(
                organization=invoice.organization,
                status__in=["trial", "active", "past_due"],
            ).exclude(pk=getattr(entitlement, "pk", None)).update(
                status="expired", ends_at=starts_at, updated_at=now
            )
            Subscription.objects.update_or_create(
                organization=invoice.organization,
                note=f"فعال‌سازی خودکار با پرداخت {marker}",
                defaults={
                    "plan": invoice.plan,
                    "status": "active",
                    "starts_at": starts_at,
                    "ends_at": plan_ends_at(invoice.plan, starts_at),
                    "amount_toman": invoice.amount_toman,
                },
            )
        if invoice.organization.status != "active":
            invoice.organization.status = "active"
            invoice.organization.save(update_fields=["status", "updated_at"])
    if invoice.kind == "sms_topup" and not already_settled:
        credit_amount = Decimal(invoice.subtotal_toman or invoice.amount_toman or 0)
        invoice.organization.sms_credit_balance_toman = Decimal(invoice.organization.sms_credit_balance_toman or 0) + credit_amount
        invoice.organization.save(update_fields=["sms_credit_balance_toman", "updated_at"])
    if not already_settled:
        invoice_snapshot_fields = []
        if invoice.discount_code_id and not invoice.discount_redeemed_at:
            DiscountCode.objects.filter(pk=invoice.discount_code_id).update(use_count=F("use_count") + 1)
            invoice.discount_redeemed_at = now
            invoice_snapshot_fields.append("discount_redeemed_at")
        if invoice.referral_user_id and invoice.referral_reward_toman > 0 and not invoice.referral_reward_credited_at:
            referrer_profile, _ = AccountProfile.objects.select_for_update().get_or_create(
                user_id=invoice.referral_user_id,
                defaults={"phone": "", "status": "active"},
            )
            referrer_profile.referral_balance_toman = (
                Decimal(referrer_profile.referral_balance_toman or 0)
                + Decimal(invoice.referral_reward_toman or 0)
            )
            referrer_profile.save(update_fields=["referral_balance_toman", "updated_at"])
            invoice.referral_reward_credited_at = now
            invoice_snapshot_fields.append("referral_reward_credited_at")
        if invoice_snapshot_fields:
            invoice.save(update_fields=[*invoice_snapshot_fields, "updated_at"])
        PlatformAuditLog.objects.create(
            actor=paid_by, action=audit_action, organization=invoice.organization,
            description=audit_description or f"فاکتور SaaS #{invoice.id} پرداخت و فعال شد.",
            metadata={
                "invoice_id": invoice.id,
                "gateway": invoice.gateway_code,
                "discount_code": getattr(invoice.discount_code, "code", ""),
                "referral_username": getattr(invoice.referral_user, "username", ""),
                "referral_reward_toman": str(invoice.referral_reward_toman or 0),
            },
        )


def _plan_duration_days(plan):
    return max(int(getattr(plan, "duration_months", 12) or 12) * 30, 1)


def open_saas_invoices_for_user(user, limit=8):
    if not getattr(user, "is_authenticated", False):
        return SaasPurchaseInvoice.objects.none()
    return (
        SaasPurchaseInvoice.objects
        .select_related("organization", "module", "plan", "purchased_by")
        .filter(status="pending_payment")
        .filter(Q(purchased_by=user) | Q(organization__owner=user) | Q(organization__memberships__user=user))
        .distinct()
        .order_by("-created_at")[:limit]
    )


def _start_saas_invoice_gateway(request, invoice, gateway):
    amount_toman = int(Decimal(invoice.amount_toman or 0))
    if (
        invoice.status == "pending_payment"
        and invoice.tracking_code
        and invoice.gateway_code
    ):
        if invoice.gateway_code != gateway.gateway:
            messages.warning(request, "یک پرداخت با درگاه دیگری در حال بررسی است. برای جلوگیری از برداشت تکراری، درگاه را تغییر ندهید.")
            return redirect("saas:module_invoice_pay", invoice_id=invoice.id)
        if gateway.gateway == "zarinpal":
            from billing.gateways import zarinpal_interstitial_url

            return redirect(zarinpal_interstitial_url(invoice.tracking_code, sandbox=bool(gateway.sandbox)))
        if gateway.gateway == "zibal":
            return redirect(f"{gateway.payment_url.rstrip('/')}/{invoice.tracking_code}")
    
    callback_url = _public_absolute_url(reverse("saas:module_invoice_callback", kwargs={"invoice_id": invoice.public_id}), request)
    if not gateway.sandbox and not settings.DEBUG and not callback_url.lower().startswith("https://"):
        messages.error(request, "برای پرداخت واقعی، دامنه و آدرس بازگشت باید HTTPS باشد.")
        return None
    if gateway.gateway == "zarinpal":
        from billing.gateways import zarinpal_interstitial_url, zarinpal_referrer_url

        request_url = "https://sandbox.zarinpal.com/pg/v4/payment/request.json" if gateway.sandbox else gateway.request_url
        payment_url = "https://sandbox.zarinpal.com/pg/StartPay" if gateway.sandbox else settings.ZARINPAL_CHECKOUT_BASE_URL
        payload = {
            "merchant_id": gateway.merchant_id,
            "currency": "IRT",
            "amount": amount_toman,
            "description": invoice.title,
            "callback_url": callback_url,
            "metadata": {"order_id": f"SaaS-{invoice.id}", "mobile": getattr(getattr(request.user, "saas_profile", None), "phone", "")},
        }
        data = _gateway_post_json(
            request_url,
            payload,
            gateway.timeout_seconds,
            headers={"Referer": zarinpal_referrer_url()},
        )
        response_data = data.get("data") or {}
        authority = str(response_data.get("authority") or "")
        if int(response_data.get("code") or 0) != 100 or not authority:
            error = data.get("errors") or response_data or {"message": "پاسخ نامعتبر از زرین‌پال"}
            messages.error(request, f"زرین‌پال توکن پرداخت صادر نکرد: {_zarinpal_error_message(error)}")
            return None
        invoice.gateway_code = gateway.gateway
        invoice.tracking_code = authority[:120]
        invoice.status = "pending_payment"
        invoice.save(update_fields=["gateway_code", "tracking_code", "status", "updated_at"])
        return redirect(zarinpal_interstitial_url(authority, sandbox=bool(gateway.sandbox)))
    if gateway.gateway == "zibal":
        merchant = gateway.merchant_id or ("zibal" if gateway.sandbox else "")
        payload = {
            "merchant": merchant,
            "amount": amount_toman * 10,
            "callbackUrl": callback_url,
            "orderId": f"SaaS-{invoice.id}",
            "description": invoice.title,
        }
        data = _gateway_post_json(gateway.request_url, payload, gateway.timeout_seconds)
        track_id = str(data.get("trackId") or "")
        if int(data.get("result") or 0) != 100 or not track_id:
            messages.error(request, f"زیبال شناسه پرداخت صادر نکرد: {data.get('message') or data}")
            return None
        invoice.gateway_code = gateway.gateway
        invoice.tracking_code = track_id[:120]
        invoice.status = "pending_payment"
        invoice.save(update_fields=["gateway_code", "tracking_code", "status", "updated_at"])
        return redirect(f"{gateway.payment_url.rstrip('/')}/{track_id}")
    messages.error(request, "پرداخت مستقیم این درگاه برای فاکتور SaaS هنوز فعال نیست. فعلاً زرین‌پال یا زیبال را به‌عنوان درگاه پیش‌فرض انتخاب کنید.")
    return None

def temporary_password(length=14):
    alphabet = string.ascii_letters + string.digits + "!@#$%"
    while True:
        value = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(ch.islower() for ch in value) and any(ch.isupper() for ch in value) and any(ch.isdigit() for ch in value):
            return value


def account_status(request):
    if not request.user.is_authenticated:
        return redirect(f"/login/?next={request.path}")
    profile, _ = AccountProfile.objects.get_or_create(
        user=request.user,
        defaults={
            "phone": request.user.username,
            "public_role": "platform_admin" if request.user.is_superuser else "individual",
            "status": "active" if request.user.is_superuser else "pending",
        },
    )
    if profile.status == "active":
        business_roles = {
            "workshop_owner": Organization.TYPE_WORKSHOP,
            "supplier": Organization.TYPE_SUPPLIER,
            "warranty_company": Organization.TYPE_WARRANTY,
            "courier": Organization.TYPE_COURIER,
        }
        target_type = business_roles.get(profile.public_role)
        if target_type:
            # A failed/partial registration used to redirect an active business
            # account back to /account/status/ forever. Verify the workspace,
            # and repair provisioning synchronously on login/status access.
            organization = business_organization_for_user(
                request.user, target_type, create_if_missing=False
            )
            owner_membership_ready = bool(
                organization
                and OrganizationMembership.objects.filter(
                    organization=organization,
                    user=request.user,
                    role="owner",
                    status="active",
                ).exists()
            )
            blocked_workspace = None
            if organization is None:
                blocked_workspace = Organization.objects.filter(
                    owner=request.user,
                    organization_type=target_type,
                    status__in=["suspended", "closed"],
                ).order_by("-updated_at", "-id").first()
            if blocked_workspace is not None:
                return render(request, "saas/account_status.html", {
                    "profile": profile,
                    "workspace_blocked": blocked_workspace,
                })
            if organization is None or not owner_membership_ready or provisioning_state(profile) != "ready":
                # A status-page GET must not synchronously create a tenant schema.
                # Enqueue legacy/incomplete workspaces once; the worker is the only
                # path that performs tenant DDL and migrations.
                if provisioning_state(profile) == "ready" and (
                    organization is None or not owner_membership_ready
                ):
                    try:
                        activate_profile_without_blocking(
                            profile, approved_by=profile.approved_by, ip_address=client_ip(request)
                        )
                        profile.refresh_from_db(fields=["metadata", "status", "updated_at"])
                    except Exception:
                        logger.exception(
                            "Could not enqueue workspace provisioning from account status",
                            extra={"user_id": request.user.pk},
                        )
                        metadata = dict(profile.metadata or {})
                        metadata.update({
                            "provisioning_state": "failed",
                            "provisioning_error": "workspace_queue_failed",
                        })
                        AccountProfile.objects.filter(pk=profile.pk).update(metadata=metadata)
                        profile.metadata = metadata
        destination = role_home_url(request.user)
        if destination != request.path:
            return redirect(destination)
    metadata = dict(profile.metadata or {})
    try:
        provisioning_attempts = int(metadata.get("provisioning_attempts") or 0)
    except (TypeError, ValueError):
        provisioning_attempts = 0
    provisioning_will_retry = (
        provisioning_state(profile) == "failed" and provisioning_attempts < 3
    )
    return render(request, "saas/account_status.html", {
        "profile": profile,
        "provisioning_will_retry": provisioning_will_retry,
    })



@active_account_required
def renewal_required(request):
    """One-time renewal notice for the owner after an entitlement expires."""
    organization = getattr(request, "organization", None)
    if not organization or organization.owner_id != request.user.id:
        return redirect(role_home_url(request.user))
    from .renewals import renewal_expiry_snapshot
    with public_schema_context():
        organization = Organization.objects.get(pk=organization.pk)
        snapshot = renewal_expiry_snapshot(organization)
    if not snapshot["has_expiry"]:
        return redirect(role_home_url(request.user))
    profile = request.user.saas_profile
    metadata = dict(profile.metadata or {})
    metadata["renewal_prompt_fingerprint"] = snapshot["fingerprint"]
    metadata["renewal_prompt_seen_at"] = timezone.now().isoformat()
    profile.metadata = metadata
    profile.save(update_fields=["metadata", "updated_at"])
    return render(request, "saas/renewal_required.html", {
        "organization": organization,
        "expired_subscription": snapshot["expired_subscription"],
        "expired_modules": snapshot["expired_modules"],
    })


def _hydrate_workshop_identity(organization):
    if not organization or organization.organization_type != Organization.TYPE_WORKSHOP:
        return organization
    try:
        context = _schema_context_for(organization.schema_name)
        with context:
            profile = WorkshopProfile.current()
            configured_name = (profile.brand_name or "").strip()
            if not configured_name and (profile.name or "").strip() not in {"", "ایران فیکسیت"}:
                configured_name = profile.name.strip()
            values = {
                "name": configured_name or organization.name,
                "phone": profile.mobile or profile.phone or organization.phone,
                "email": profile.email or organization.email,
                "province": profile.province or organization.province,
                "city": profile.city or organization.city,
                "address": profile.address or organization.address,
            }
        changed_values = {
            field: value
            for field, value in values.items()
            if value and getattr(organization, field) != value
        }
        if changed_values:
            changed_values["updated_at"] = timezone.now()
            with public_schema_context():
                Organization.objects.filter(pk=organization.pk).update(**changed_values)
            for field, value in changed_values.items():
                if field != "updated_at":
                    setattr(organization, field, value)
    except Exception:
        pass
    return organization

def _empty_technician_stats():
    return {
        "active_workshops": 0,
        "assigned_repairs": 0,
        "successful_repairs": 0,
        "failed_repairs": 0,
        "returned_repairs": 0,
        "in_progress": 0,
        "done": 0,
        "success_rate": 0,
        "repair_profit_total": Decimal("0"),
        "technician_fee_total": Decimal("0"),
        "shop_profit_total": Decimal("0"),
        "part_profit_total": Decimal("0"),
    }


def _technician_portal_context(request, profile):
    """Collect technician data without cross-schema joins.

    Memberships and users live in the public schema, while repair rows live in
    each workshop schema. A broken tenant must be reported as one workshop-level
    warning and must never take the whole technician panel down.
    """
    context = {
        "profile": profile,
        "memberships": [],
        "active_technician_memberships": [],
        "pending_memberships": [],
        "technician_profiles": [],
        "assigned_items": [],
        "tech_stats": _empty_technician_stats(),
        "workshop_profit_rows": [],
        "open_saas_invoices": [],
        "technician_data_errors": [],
    }
    try:
        with _public_schema_context():
            active_memberships = list(
                OrganizationMembership.objects
                .select_related("organization", "organization__owner", "created_by")
                .filter(user_id=request.user.pk, status="active", role="technician")
                .order_by("-is_primary", "id")
            )
            pending_memberships = list(
                OrganizationMembership.objects
                .select_related("organization", "organization__owner", "created_by")
                .filter(user_id=request.user.pk, status="pending", role="technician")
                .order_by("id")
            )
            context["open_saas_invoices"] = list(open_saas_invoices_for_user(request.user))
    except Exception as exc:
        logger.exception("Could not load technician public memberships", extra={"user_id": request.user.pk})
        context["technician_data_errors"].append({
            "workshop": "حساب کاربری",
            "message": "عضویت‌های تعمیرکار از بخش عمومی سامانه خوانده نشد.",
            "code": exc.__class__.__name__,
        })
        active_memberships = []
        pending_memberships = []

    context["memberships"] = active_memberships
    context["active_technician_memberships"] = active_memberships
    context["pending_memberships"] = pending_memberships

    for membership in pending_memberships + active_memberships:
        organization = membership.organization
        try:
            _hydrate_workshop_identity(organization)
        except Exception:
            logger.exception("Could not hydrate workshop identity", extra={"organization_id": organization.pk})
        inviter = membership.created_by
        owner = organization.owner
        membership.inviter_name = (inviter.get_full_name() or inviter.username) if inviter else "مدیریت تعمیرگاه"
        membership.manager_name = (owner.get_full_name() or owner.username) if owner else membership.inviter_name
        owner_profile = getattr(owner, "saas_profile", None) if owner else None
        membership.manager_phone = (getattr(owner_profile, "phone", "") or getattr(owner, "username", "")) if owner else ""

    assigned_items = []
    technician_profiles = []
    assigned_repair_ids = set()
    successful_repair_ids = set()
    failed_repair_ids = set()
    returned_repair_ids = set()
    in_progress_repair_ids = set()
    done_repair_ids = set()
    technician_fee_total = Decimal("0")
    shop_profit_total = Decimal("0")
    part_profit_total = Decimal("0")
    extra_cost_total = Decimal("0")
    workshop_profit_rows = []

    for membership in active_memberships:
        organization = membership.organization
        try:
            with _schema_context_for(organization.schema_name):
                # The schema already isolates the workshop. Do not join the tenant
                # model back to the public Organization table in the filter.
                org_profiles = list(
                    Technician.all_objects.filter(user_id=request.user.pk)
                    .order_by("name")
                )
                org_items = list(
                    RepairIssueCost.all_objects.filter(technician__user_id=request.user.pk)
                    .select_related(
                        "repair", "repair__device", "repair__device__customer",
                        "technician", "assigned_by",
                    )
                    .order_by("-repair__created_at", "title")[:120]
                )
        except Exception as exc:
            logger.exception(
                "Could not load technician tenant data",
                extra={"user_id": request.user.pk, "organization_id": organization.pk, "schema": organization.schema_name},
            )
            membership.technician_data_error = exc.__class__.__name__
            context["technician_data_errors"].append({
                "workshop": organization.name,
                "message": "اطلاعات ارجاع‌ها از schema این تعمیرگاه خوانده نشد؛ سایر تعمیرگاه‌ها همچنان نمایش داده می‌شوند.",
                "code": exc.__class__.__name__,
            })
            continue

        for technician in org_profiles:
            technician.portal_workshop_name = organization.name
        technician_profiles.extend(org_profiles)
        org_repair_ids = set()
        org_technician_fee = Decimal("0")
        org_shop_profit = Decimal("0")
        org_part_profit = Decimal("0")
        for item in org_items:
            manager = item.assigned_by or organization.owner
            item.assignment_manager_name = (manager.get_full_name() or manager.username) if manager else "مدیریت تعمیرگاه"
            item.assignment_manager_username = getattr(manager, "username", "") if manager else ""
            item.workshop_name = organization.name
            item.portal_organization_id = organization.pk
            item.portal_proposed_label = {
                "checking": "در حال بررسی", "waiting_part": "منتظر قطعه", "repairing": "در حال تعمیر",
                "done": "آماده برای تأیید تعمیرگاه", "failed": "تعمیر ناموفق",
            }.get(item.technician_proposed_status, "")
            item.portal_technician_cost = (item.part_buy_price or Decimal("0")) + (item.technician_fee or Decimal("0")) + (item.extra_cost or Decimal("0"))
            assigned_items.append(item)
            repair = item.repair
            repair_key = (organization.pk, repair.pk)
            org_repair_ids.add(repair.pk)
            assigned_repair_ids.add(repair_key)
            if repair.repair_result == "success" or repair.status in {"done", "delivered"}:
                successful_repair_ids.add(repair_key)
            if repair.repair_result == "failed":
                failed_repair_ids.add(repair_key)
            if repair.status == "returned":
                returned_repair_ids.add(repair_key)
            if repair.status in {"checking", "repairing"}:
                in_progress_repair_ids.add(repair_key)
            if repair.status in {"done", "delivered"}:
                done_repair_ids.add(repair_key)
            technician_fee = item.technician_fee or Decimal("0")
            shop_profit = item.shop_profit or Decimal("0")
            part_profit = item.part_profit or Decimal("0")
            extra_cost = item.extra_cost or Decimal("0")
            technician_fee_total += technician_fee
            shop_profit_total += shop_profit
            part_profit_total += part_profit
            extra_cost_total += extra_cost
            org_technician_fee += technician_fee
            org_shop_profit += shop_profit
            org_part_profit += part_profit
        workshop_profit_rows.append({
            "workshop_name": organization.name,
            "referrals": len(org_repair_ids),
            "technician_fee_total": org_technician_fee,
            "shop_profit_total": org_shop_profit,
            "part_profit_total": org_part_profit,
            "total": org_technician_fee + org_shop_profit + org_part_profit,
        })

    assigned_items.sort(key=lambda item: item.repair.created_at, reverse=True)
    assigned_items = assigned_items[:80]

    # Device model media belongs to the shared catalog. Resolve URLs in public
    # after tenant repair rows are collected, then attach plain strings to the
    # view objects so the template never performs a cross-schema join.
    device_image_map = {}
    try:
        with public_schema_context():
            for catalog_item in PlatformCatalogItem.objects.filter(
                item_type="device_model",
                is_active=True,
            ).exclude(image_url="").order_by("id"):
                key = (
                    (catalog_item.parent_name or "").strip().casefold(),
                    (catalog_item.name or "").strip().casefold(),
                )
                if key[1] and key not in device_image_map and catalog_item.image_src:
                    device_image_map[key] = catalog_item.image_src
            for catalog_item in PlatformCatalogItem.objects.filter(
                item_type="device_model",
                is_active=True,
                image_file__isnull=False,
            ).exclude(image_file="").order_by("id"):
                key = (
                    (catalog_item.parent_name or "").strip().casefold(),
                    (catalog_item.name or "").strip().casefold(),
                )
                if key[1] and catalog_item.image_src:
                    device_image_map[key] = catalog_item.image_src
    except Exception:
        logger.exception("Could not load technician device model images")

    for item in assigned_items:
        device = getattr(getattr(item, "repair", None), "device", None)
        key = (
            (getattr(device, "brand", "") or "").strip().casefold(),
            (getattr(device, "model", "") or "").strip().casefold(),
        )
        item.device_model_image = device_image_map.get(key, "")

    assigned_repairs_total = len(assigned_repair_ids)
    successful_repairs = len(successful_repair_ids)
    repair_profit_total = technician_fee_total + shop_profit_total + part_profit_total + extra_cost_total
    success_rate = round((successful_repairs / assigned_repairs_total) * 100) if assigned_repairs_total else 0
    context.update({
        "technician_profiles": technician_profiles,
        "assigned_items": assigned_items,
        "workshop_profit_rows": workshop_profit_rows,
        "tech_stats": {
            "active_workshops": len(active_memberships),
            "assigned_repairs": assigned_repairs_total,
            "successful_repairs": successful_repairs,
            "failed_repairs": len(failed_repair_ids),
            "returned_repairs": len(returned_repair_ids),
            "in_progress": len(in_progress_repair_ids),
            "done": len(done_repair_ids),
            "success_rate": success_rate,
            "repair_profit_total": repair_profit_total,
            "technician_fee_total": technician_fee_total,
            "shop_profit_total": shop_profit_total,
            "part_profit_total": part_profit_total,
        },
    })
    return context


def _notify_workshop_from_courier_mission(mission, kind, message):
    """Write courier events back to the owning workshop schema."""
    workshop = mission.workshop
    try:
        with _schema_context_for(workshop.schema_name):
            repair = Repair.all_objects.filter(pk=mission.repair_id, organization_id=workshop.id).first()
            if not repair:
                return
            if RepairNotification.all_objects.filter(repair=repair, kind=kind, message=message).exists():
                return
            RepairNotification.all_objects.create(
                organization_id=workshop.id,
                repair=repair,
                kind=kind,
                channel="internal",
                recipient="پنل",
                message=message,
                link=reverse("repairs:detail", kwargs={"repair_id": repair.id}),
                delivery_status="manual_done",
                is_sent=True,
                sent_at=timezone.now(),
            )
    except Exception:
        logger.exception("Could not write courier mission notification", extra={"mission_id": mission.id})


@active_account_required
def account_home(request):
    profile = request.user.saas_profile
    memberships = request.user.organization_memberships.select_related("organization", "organization__owner", "created_by").filter(status="active")
    pending_memberships = request.user.organization_memberships.select_related("organization", "organization__owner", "created_by").filter(status="pending", role="technician")

    if profile.public_role == "technician":
        if request.method == "POST" and request.POST.get("action") in {"propose_repair_status", "submit_repair_work"}:
            organization_id = only_digits(request.POST.get("organization_id"))
            item_id = only_digits(request.POST.get("item_id"))
            proposed_status = (request.POST.get("proposed_status") or "").strip()
            allowed_statuses = {"checking", "waiting_part", "repairing", "done", "failed"}
            with public_schema_context():
                membership = OrganizationMembership.objects.select_related("organization").filter(
                    user_id=request.user.pk, organization_id=organization_id, role="technician", status="active"
                ).first()
            if not membership or proposed_status not in allowed_statuses:
                messages.error(request, "درخواست ثبت کار یا تغییر وضعیت معتبر نیست.")
                return redirect("saas:account_home")

            def tech_money(field):
                raw = normalize_digits(request.POST.get(field, "") or "").replace(",", "").strip()
                try:
                    return max(Decimal(raw or "0"), Decimal("0"))
                except (InvalidOperation, ValueError):
                    return Decimal("0")

            try:
                with _schema_context_for(membership.organization.schema_name):
                    item = get_object_or_404(
                        RepairIssueCost.all_objects.select_related("repair", "technician"),
                        pk=item_id, technician__user_id=request.user.pk,
                    )
                    item.part_name = (request.POST.get("part_name") or item.part_name or "").strip()[:200]
                    quality = (request.POST.get("part_quality") or item.part_quality or "none").strip()
                    if quality in dict(RepairIssueCost.PART_QUALITY):
                        item.part_quality = quality
                    item.part_buy_price = tech_money("part_buy_price")
                    item.technician_fee = tech_money("technician_fee")
                    item.extra_cost = tech_money("extra_cost")
                    item.seller = (request.POST.get("seller") or item.seller or "").strip()[:200]
                    payment_method = (request.POST.get("payment_method") or item.payment_method or "none").strip()
                    if payment_method in dict(RepairIssueCost.PAYMENT_METHOD):
                        item.payment_method = payment_method
                    technician_note = (request.POST.get("work_note") or "").strip()[:1200]
                    if technician_note:
                        item.note = technician_note
                    item.technician_proposed_status = proposed_status
                    item.technician_proposed_note = (request.POST.get("proposed_note") or "").strip()[:500]
                    item.technician_proposed_at = timezone.now()
                    item.save(update_fields=[
                        "part_name", "part_quality", "part_buy_price", "technician_fee", "extra_cost",
                        "seller", "payment_method", "note", "technician_proposed_status",
                        "technician_proposed_note", "technician_proposed_at", "updated_at",
                    ])
                    sync_repair_invoice_total(item.repair)
                if proposed_status == "done":
                    messages.success(request, "هزینه‌ها و نتیجه کار ثبت شد و پرونده برای قیمت‌گذاری نهایی و تأیید تعمیرگاه ارسال شد.")
                else:
                    messages.success(request, "اطلاعات کار و وضعیت پیشنهادی ذخیره شد. پس از تأیید تعمیرگاه روی پرونده نهایی اعمال می‌شود.")
            except Exception:
                logger.exception("Technician work submission failed", extra={"item_id": item_id, "organization_id": organization_id})
                messages.error(request, "ثبت اطلاعات کار تعمیرکار انجام نشد؛ دوباره تلاش کنید.")
            return redirect("saas:account_home")
        return render(request, "saas/technician_home.html", _technician_portal_context(request, profile))

    if profile.public_role == "courier":
        action = (request.POST.get("action") or "").strip() if request.method == "POST" else ""
        mission_id = only_digits(request.POST.get("mission_id")) if request.method == "POST" else ""
        if action in {"accept_courier_mission", "courier_mark_delivered"} and mission_id:
            with public_schema_context(), transaction.atomic():
                mission = CourierDeliveryMission.objects.select_for_update().select_related("workshop", "assigned_courier").filter(pk=int(mission_id)).first()
                if not mission:
                    messages.error(request, "مأموریت پیک پیدا نشد.")
                    return redirect("saas:account_home")
                if action == "accept_courier_mission":
                    if profile.status != "active":
                        messages.error(request, "پروفایل پیک برای پذیرش مأموریت باید فعال باشد.")
                        return redirect("saas:account_home")
                    if mission.payment_status != "paid" or mission.status != "available" or mission.assigned_courier_id:
                        messages.warning(request, "این مأموریت دیگر برای پذیرش آزاد نیست.")
                        return redirect("saas:account_home")
                    if profile.city and mission.workshop.city and profile.city != mission.workshop.city and profile.city != mission.destination_city:
                        messages.error(request, "این مأموریت خارج از محدوده شهر ثبت‌شده پیک است.")
                        return redirect("saas:account_home")
                    mission.assigned_courier = request.user
                    mission.status = "accepted"
                    mission.accepted_at = timezone.now()
                    mission.save(update_fields=["assigned_courier", "status", "accepted_at", "updated_at"])
                    courier_name = request.user.get_full_name() or request.user.username
                    courier_phone = profile.phone or request.user.username
                    _notify_workshop_from_courier_mission(
                        mission,
                        "courier_requested",
                        f"پیک {courier_name} مأموریت تحویل قبض {mission.repair_code} را پذیرفت. تماس: {courier_phone}",
                    )
                    messages.success(request, "مأموریت برای شما رزرو شد. پس از تحویل دستگاه از تعمیرگاه، وضعیت در همین پنل تغییر می‌کند.")
                    return redirect("saas:account_home")
                if action == "courier_mark_delivered":
                    if mission.assigned_courier_id != request.user.id:
                        messages.error(request, "این مأموریت به پیک دیگری واگذار شده است.")
                        return redirect("saas:account_home")
                    if mission.status != "picked_up":
                        messages.warning(request, "ابتدا تعمیرگاه باید تحویل دستگاه به پیک را ثبت کند.")
                        return redirect("saas:account_home")
                    mission.status = "delivered"
                    mission.delivered_at = timezone.now()
                    mission.save(update_fields=["status", "delivered_at", "updated_at"])
                    _notify_workshop_from_courier_mission(
                        mission,
                        "courier_dispatched",
                        f"پیک تحویل قبض {mission.repair_code} به مشتری را انجام‌شده اعلام کرد. لطفاً تحویل نهایی پرونده را بررسی و ثبت کنید.",
                    )
                    messages.success(request, "تحویل به مشتری ثبت شد و تعمیرگاه مطلع شد.")
                    return redirect("saas:account_home")

        with public_schema_context():
            available_qs = CourierDeliveryMission.objects.select_related("workshop").filter(
                status="available", payment_status="paid", assigned_courier__isnull=True
            )
            if profile.city:
                available_qs = available_qs.filter(Q(workshop__city=profile.city) | Q(destination_city=profile.city))
            elif profile.province:
                available_qs = available_qs.filter(Q(workshop__province=profile.province) | Q(destination_province=profile.province))
            available_missions = list(available_qs.order_by("-paid_at", "-updated_at")[:40])
            my_active_missions = list(
                CourierDeliveryMission.objects.select_related("workshop").filter(
                    assigned_courier=request.user, status__in=["accepted", "picked_up"]
                ).order_by("-updated_at")[:30]
            )
            completed_courier_missions = list(
                CourierDeliveryMission.objects.select_related("workshop").filter(
                    assigned_courier=request.user, status="delivered"
                ).order_by("-delivered_at", "-updated_at")[:15]
            )
            courier_stats = {
                "available": CourierDeliveryMission.objects.filter(status="available", payment_status="paid", assigned_courier__isnull=True).count(),
                "mine": CourierDeliveryMission.objects.filter(assigned_courier=request.user, status__in=["accepted", "picked_up"]).count(),
                "picked_up": CourierDeliveryMission.objects.filter(assigned_courier=request.user, status="picked_up").count(),
                "delivered": CourierDeliveryMission.objects.filter(assigned_courier=request.user, status="delivered").count(),
            }
        return render(request, "saas/courier_home.html", {
            "profile": profile,
            "memberships": memberships,
            "pending_memberships": pending_memberships,
            "available_missions": available_missions,
            "my_active_missions": my_active_missions,
            "completed_courier_missions": completed_courier_missions,
            "courier_stats": courier_stats,
            "open_saas_invoices": open_saas_invoices_for_user(request.user),
        })

    online_expiry_cutoff = timezone.now() - timedelta(days=3)
    stale_online_ids = list(
        OnlineRepairLead.all_objects.filter(
            status__in=["proposal_open", "priced", "customer_notified", "matched"],
            published_at__lt=online_expiry_cutoff,
        ).values_list("id", flat=True)[:500]
    )
    if stale_online_ids:
        OnlineRepairLead.all_objects.filter(id__in=stale_online_ids).exclude(status="matched").update(status="expired", updated_at=timezone.now())
        OnlineRepairOffer.objects.filter(lead_id__in=stale_online_ids, status__in=["submitted", "seen"]).update(
            status="expired", updated_at=timezone.now()
        )

    online_repair_leads = list(
        OnlineRepairLead.all_objects
        .filter(Q(customer_user=request.user) | Q(phone=profile.phone, status__in=["proposal_open", "priced", "customer_notified", "matched", "expired", "converted", "customer_repaired"]))
        .prefetch_related(
            "workshop_offers__workshop",
            Prefetch(
                "connections",
                queryset=OnlineRepairConnection.all_objects.filter(status="active").select_related("workshop", "offer"),
                to_attr="_active_connections",
            ),
        )
        .select_related("selected_offer__workshop")
        .order_by("-created_at")[:30]
    )
    online_offer_rows = []
    best_prices = []
    active_request_count = 0
    accepted_connection_count = 0
    for lead in online_repair_leads:
        offers = list(lead.workshop_offers.all())
        online_offer_rows.extend(offers)
        priced = []
        for offer in offers:
            amount = offer.final_price_toman or offer.price_min_toman or offer.price_max_toman
            if amount and amount > 0:
                priced.append((Decimal(amount), offer))
        priced.sort(key=lambda item: item[0])
        lead.portal_offer_count = len(offers)
        lead.portal_best_offer = priced[0][1] if priced else None
        lead.portal_best_price = priced[0][0] if priced else None
        lead.portal_accepted_offer = lead.selected_offer
        lead.portal_connection = getattr(lead, "connection", None)
        if lead.is_offer_window_open:
            active_request_count += 1
        if lead.portal_connection and lead.portal_connection.status == "active":
            accepted_connection_count += 1
        if lead.portal_best_price:
            best_prices.append(lead.portal_best_price)
    online_offer_rows.sort(key=lambda offer: offer.created_at or timezone.now(), reverse=True)
    customer_online_stats = {
        "requests": len(online_repair_leads),
        "active_requests": active_request_count,
        "offers": len(online_offer_rows),
        "best_price": min(best_prices) if best_prices else Decimal("0"),
        "connections": accepted_connection_count,
    }
    customer_repairs = []
    if profile.phone:
        with public_schema_context():
            repair_organizations = list(
                Organization.objects.filter(
                    organization_type=Organization.TYPE_WORKSHOP,
                    status__in=["trial", "active"],
                ).exclude(schema_name="").only("id", "name", "schema_name")
            )
        for repair_organization in repair_organizations:
            try:
                with _schema_context_for(repair_organization.schema_name):
                    rows = list(
                        Repair.all_objects.filter(device__customer__phone=profile.phone)
                        .select_related("device", "device__customer")
                        .order_by("-created_at")[:30]
                    )
                for row in rows:
                    row.portal_organization_name = repair_organization.name
                    row.portal_organization_id = repair_organization.id
                customer_repairs.extend(rows)
            except Exception:
                logger.exception(
                    "Could not read individual repair history from tenant",
                    extra={"organization_id": repair_organization.id, "schema": repair_organization.schema_name, "user_id": request.user.pk},
                )
        customer_repairs.sort(key=lambda row: row.created_at or timezone.now(), reverse=True)
        customer_repairs = customer_repairs[:60]
    active_customer_repairs = [row for row in customer_repairs if row.status != "delivered"]
    customer_repair_history = [row for row in customer_repairs if row.status == "delivered"]
    active_auctions = AuctionItem.objects.filter(status="open").order_by("-created_at")[:8]
    my_bids = AuctionBid.objects.filter(bidder_user=request.user).select_related("auction").order_by("-created_at")[:10]
    return render(request, "saas/account_home.html", {
        "profile": profile,
        "memberships": memberships,
        "pending_memberships": pending_memberships,
        "online_repair_leads": online_repair_leads,
        "online_offer_rows": online_offer_rows,
        "customer_online_stats": customer_online_stats,
        "customer_repairs": customer_repairs,
        "active_customer_repairs": active_customer_repairs,
        "customer_repair_history": customer_repair_history,
        "active_auctions": active_auctions,
        "my_bids": my_bids,
        "open_saas_invoices": open_saas_invoices_for_user(request.user),
    })


@active_account_required
def technician_account_profile(request):
    profile = request.user.saas_profile
    if profile.public_role != "technician":
        return HttpResponseForbidden("این صفحه فقط برای حساب تعمیرکار است.")

    if request.method == "POST":
        first_name = normalize_digits(request.POST.get("first_name", "")).strip()[:150]
        last_name = normalize_digits(request.POST.get("last_name", "")).strip()[:150]
        expertise = normalize_digits(request.POST.get("expertise", "")).strip()[:260]
        try:
            location = canonical_person_location(
                province=normalize_digits(request.POST.get("province", "")).strip()[:80],
                city=normalize_digits(request.POST.get("city", "")).strip()[:80],
                address=normalize_digits(request.POST.get("address", "")).strip()[:1200],
                latitude=request.POST.get("latitude"),
                longitude=request.POST.get("longitude"),
            )
        except ValidationError as exc:
            messages.error(request, "؛ ".join(exc.messages))
            return redirect("saas:technician_account_profile")
        image = request.FILES.get("profile_image")
        remove_image = request.POST.get("remove_profile_image") == "on"

        if not first_name or not last_name:
            messages.error(request, "نام و نام خانوادگی تعمیرکار الزامی است.")
            return redirect("saas:technician_account_profile")
        if image:
            upload_error = validate_image_upload(image)
            if upload_error:
                messages.error(request, upload_error)
                return redirect("saas:technician_account_profile")

        with public_schema_context(), transaction.atomic():
            locked_profile = AccountProfile.objects.select_for_update().get(pk=profile.pk)
            user = User.objects.select_for_update().get(pk=request.user.pk)
            user.first_name = first_name
            user.last_name = last_name
            user.save(update_fields=["first_name", "last_name"])
            locked_profile.expertise = expertise
            locked_profile.province = location["province"]
            locked_profile.city = location["city"]
            locked_profile.address = location["address"]
            locked_profile.latitude = location["latitude"]
            locked_profile.longitude = location["longitude"]
            update_fields = ["expertise", "province", "city", "address", "latitude", "longitude", "updated_at"]
            if remove_image:
                locked_profile.profile_image = None
                locked_profile.profile_image_status = "none"
                locked_profile.profile_image_submitted_at = None
                locked_profile.profile_image_reviewed_at = timezone.now()
                locked_profile.profile_image_reviewed_by = None
                update_fields.extend([
                    "profile_image", "profile_image_status", "profile_image_submitted_at",
                    "profile_image_reviewed_at", "profile_image_reviewed_by",
                ])
            elif image:
                locked_profile.profile_image = image
                locked_profile.profile_image_status = "pending"
                locked_profile.profile_image_submitted_at = timezone.now()
                locked_profile.profile_image_reviewed_at = None
                locked_profile.profile_image_reviewed_by = None
                update_fields.extend([
                    "profile_image", "profile_image_status", "profile_image_submitted_at",
                    "profile_image_reviewed_at", "profile_image_reviewed_by",
                ])
            locked_profile.save(update_fields=list(dict.fromkeys(update_fields)))
            membership_ids = list(
                OrganizationMembership.objects.filter(
                    user_id=request.user.id,
                    role="technician",
                    status="active",
                    created_by_id__isnull=False,
                    is_primary=False,
                ).values_list("id", flat=True)
            )

        for active_membership_id in membership_ids:
            try:
                result = reconcile_technician_membership_record(
                    active_membership_id, force_active=True
                )
                if not result.get("ok"):
                    logger.error(
                        "technician profile reconciliation returned an error",
                        extra={
                            "user_id": request.user.id,
                            "membership_id": active_membership_id,
                            "result": result,
                        },
                    )
            except Exception:
                logger.exception(
                    "technician profile sync failed",
                    extra={
                        "user_id": request.user.id,
                        "membership_id": active_membership_id,
                    },
                )

        if image:
            messages.success(request, "پروفایل ذخیره شد. تصویر جدید پس از تأیید سوپرادمین به‌صورت عمومی نمایش داده می‌شود.")
        else:
            messages.success(request, "پروفایل تعمیرکار به‌روزرسانی شد.")
        return redirect("saas:technician_account_profile")

    provinces, city_map = province_city_choices()
    return render(request, "saas/technician_account_profile.html", {
        "profile": profile,
        "iran_provinces": provinces,
        "iran_city_map": city_map,
    })


@platform_admin_required
def technician_photo_reviews(request):
    if request.method == "POST":
        if request.POST.get("image_scope") == "workshop":
            organization_id = only_digits(request.POST.get("organization_id"))
            image_kind = request.POST.get("image_kind")
            action = request.POST.get("action")
            if image_kind not in {"logo", "cover"} or action not in {"approve", "reject"}:
                messages.error(request, "درخواست بررسی تصویر تعمیرگاه معتبر نیست.")
                return redirect("saas:technician_photo_reviews")
            with public_schema_context():
                organization = get_object_or_404(Organization, pk=organization_id, organization_type=Organization.TYPE_WORKSHOP)
                schema_name = operational_schema_for_organization(organization)
            with _schema_context_for(schema_name), transaction.atomic():
                workshop = WorkshopProfile.all_objects.select_for_update().filter(organization_id=organization.id).first()
                if not workshop:
                    workshop = WorkshopProfile.all_objects.select_for_update().first()
                if not workshop:
                    messages.error(request, "پروفایل تعمیرگاه برای بررسی تصویر پیدا نشد.")
                    return redirect("saas:technician_photo_reviews")
                status_field = f"{image_kind}_image_status"
                setattr(workshop, status_field, "approved" if action == "approve" else "rejected")
                workshop.save(update_fields=[status_field, "updated_at"])
            messages.success(request, "تصویر تعمیرگاه برای نمایش عمومی تأیید شد." if action == "approve" else "تصویر تعمیرگاه رد شد و عمومی نمایش داده نمی‌شود.")
            return redirect("saas:technician_photo_reviews")
        profile_id = only_digits(request.POST.get("profile_id"))
        action = request.POST.get("action")
        if action not in {"approve", "reject"} or not profile_id:
            messages.error(request, "درخواست بررسی تصویر معتبر نیست.")
            return redirect("saas:technician_photo_reviews")
        with public_schema_context(), transaction.atomic():
            profile = get_object_or_404(
                AccountProfile.objects.select_for_update(),
                pk=profile_id, profile_image_status="pending",
            )
            profile.profile_image_status = "approved" if action == "approve" else "rejected"
            profile.profile_image_reviewed_at = timezone.now()
            profile.profile_image_reviewed_by = request.user
            profile.save(update_fields=[
                "profile_image_status", "profile_image_reviewed_at",
                "profile_image_reviewed_by", "updated_at",
            ])
        messages.success(request, "تصویر تعمیرکار تأیید شد." if action == "approve" else "تصویر تعمیرکار رد شد و در نمایش عمومی استفاده نمی‌شود.")
        return redirect("saas:technician_photo_reviews")

    status = (request.GET.get("status") or "pending").strip()
    with public_schema_context():
        rows = AccountProfile.objects.select_related("user", "profile_image_reviewed_by").filter(profile_image__isnull=False)
        if status in {"pending", "approved", "rejected"}:
            rows = rows.filter(profile_image_status=status)
        review_rows = list(rows.order_by("-profile_image_submitted_at", "-updated_at")[:250])
        pending_count = AccountProfile.objects.filter(profile_image_status="pending").count()
        workshop_organizations = list(Organization.objects.filter(organization_type=Organization.TYPE_WORKSHOP, status__in=["trial", "active"]).exclude(schema_name="").order_by("name")[:300])
    workshop_photo_rows = []
    for organization in workshop_organizations:
        try:
            with _schema_context_for(operational_schema_for_organization(organization)):
                workshop = WorkshopProfile.all_objects.filter(organization_id=organization.id).first() or WorkshopProfile.all_objects.first()
                if not workshop:
                    continue
                candidates = (("logo", "لوگوی تعمیرگاه", workshop.logo_image, workshop.logo_image_status), ("cover", "کاور تعمیرگاه", workshop.cover_image, workshop.cover_image_status))
                for kind, label, image, image_status in candidates:
                    if image and (status == "all" or image_status == status):
                        workshop_photo_rows.append({"organization": organization, "kind": kind, "label": label, "image": image, "status": image_status, "updated_at": workshop.updated_at})
        except Exception:
            logger.exception("Could not load workshop image review row", extra={"organization_id": organization.id})
    pending_count += sum(1 for row in workshop_photo_rows if row["status"] == "pending")
    return render(request, "saas/technician_photo_reviews.html", {
        "rows": review_rows,
        "status": status,
        "pending_count": pending_count,
        "workshop_photo_rows": workshop_photo_rows,
    })


@active_account_required
def account_offer_contact(request, offer_id):
    if request.method != "POST":
        return redirect("saas:account_home")
    profile = request.user.saas_profile
    action = (request.POST.get("action") or "select_offer").strip()
    if action not in {"select_offer", "start_contact"}:
        messages.error(request, "عملیات پیشنهاد معتبر نیست.")
        return redirect("saas:account_home")
    contact_started = False
    with transaction.atomic():
        offer = get_object_or_404(
            OnlineRepairOffer.objects.select_for_update().select_related("lead", "workshop"),
            pk=offer_id,
            status__in=["submitted", "seen", "accepted"],
        )
        lead = OnlineRepairLead.all_objects.select_for_update().get(pk=offer.lead_id)
        if lead.customer_user_id != request.user.id and normalize_phone(lead.phone) != normalize_phone(profile.phone):
            raise Http404
        now = timezone.now()
        if not lead.is_offer_window_open:
            messages.error(request, "مهلت سه‌روزهٔ قیمت‌دهی و انتخاب پایان یافته است؛ ارتباط فعال قبلی باقی می‌ماند.")
            return redirect("saas:account_home")
        if action == "select_offer":
            if offer.status not in {"submitted", "seen", "accepted"}:
                messages.error(request, "این پیشنهاد دیگر قابل انتخاب نیست.")
            elif lead.selected_offer_id == offer.pk:
                messages.info(request, "این پیشنهاد از قبل ترجیح فعلی شماست؛ برای نمایش اطلاعات تماس، شروع ارتباط را جداگانه بزنید.")
            elif lead.selected_offer_at and now < lead.selected_offer_at + timedelta(hours=6):
                messages.error(request, lead.selection_remaining_display + ".")
            else:
                lead.selected_offer = offer
                lead.selected_offer_at = now
                lead.save(update_fields=["selected_offer", "selected_offer_at", "updated_at"])
                messages.success(request, "ترجیح شما ثبت شد؛ شماره تماس هنوز برای تعمیرگاه نمایش داده نشده است.")
            return redirect("saas:account_home")

        if lead.selected_offer_id != offer.pk:
            messages.error(request, "ابتدا این پیشنهاد را به‌عنوان ترجیح خود انتخاب کنید؛ سپس شروع ارتباط را بزنید.")
            return redirect("saas:account_home")
        active_connection = OnlineRepairConnection.all_objects.select_for_update().filter(
            lead=lead, status="active"
        ).first()
        if active_connection and active_connection.offer_id == offer.pk:
            messages.info(request, "ارتباط با این تعمیرگاه از قبل فعال است.")
        else:
            if active_connection:
                active_connection.status = "closed"
                active_connection.save(update_fields=["status", "updated_at"])
            OnlineRepairConnection.all_objects.create(
                organization_id=lead.organization_id,
                lead=lead,
                offer=offer,
                workshop=offer.workshop,
                customer_user=request.user,
                customer_name=lead.customer_name,
                customer_phone=lead.phone,
                status="active",
                established_at=now,
            )
            offer.status = "accepted"
            offer.accepted_at = offer.accepted_at or now
            offer.contact_shared_at = offer.contact_shared_at or now
            offer.save(update_fields=["status", "accepted_at", "contact_shared_at", "updated_at"])
            if lead.status != "matched":
                lead.status = "matched"
                lead.save(update_fields=["status", "updated_at"])
            contact_started = True

    if contact_started:
        publish(
            [organization_group(offer.workshop_id)],
            title="ارتباط درخواست آنلاین آغاز شد",
            message=f"{lead.customer_name} ارتباط با پیشنهاد شما برای {lead.device_brand} {lead.device_model} را آغاز کرد.",
            level="success",
            link="/repairs/online/?status=matched",
            event="online_repair_connection",
        )
        messages.success(request, "ارتباط فعال شد و اطلاعات تماس فقط برای این تعمیرگاه نمایش داده شد.")
    return redirect("saas:account_home")


@active_account_required
def account_membership_action(request, membership_id):
    if request.method != "POST":
        return redirect("saas:account_home")
    action = request.POST.get("action")
    if action not in {"accept", "reject", "disconnect"}:
        messages.error(request, "عملیات عضویت معتبر نیست.")
        return redirect("saas:account_home")

    # Shared membership rows must always be read and changed in ``public``.
    # Do not keep one transaction open while switching between public and tenant
    # schemas; each side is committed independently so a missing tenant row can
    # be restored safely without saving the shared Organization from a tenant.
    with public_schema_context(), transaction.atomic():
        # Lock only the membership row. PostgreSQL rejects FOR UPDATE when
        # select_related adds nullable outer-joined tables (created_by/owner).
        membership = get_object_or_404(
            OrganizationMembership.objects.select_for_update(),
            pk=membership_id,
            user_id=request.user.id,
            role="technician",
            status__in=["pending", "active"],
            created_by_id__isnull=False,
            is_primary=False,
        )
        organization_id = membership.organization_id
        membership_status = membership.status
        organization = Organization.objects.only("name", "schema_name").get(pk=organization_id)
        organization_name = organization.name
        organization_schema = organization.schema_name
        technician_name = request.user.get_full_name() or request.user.username

    if action == "accept":
        # Commit the shared membership first, then build the tenant Technician row.
        # This ordering prevents list/assignment queries from observing a pending
        # membership after the technician already accepted the invitation.
        was_pending = membership_status == "pending"
        if was_pending:
            with public_schema_context(), transaction.atomic():
                OrganizationMembership.objects.filter(pk=membership_id).update(
                    status="active",
                    is_primary=False,
                    updated_at=timezone.now(),
                )
            membership_status = "active"

        try:
            result = reconcile_technician_membership_record(membership_id, force_active=True)
        except Exception:
            logger.exception(
                "technician membership reconciliation failed during acceptance",
                extra={"membership_id": membership_id, "organization_id": organization_id},
            )
            result = {"ok": False, "status": "schema_sync_failed"}
        if not result.get("ok"):
            if was_pending:
                with public_schema_context():
                    OrganizationMembership.objects.filter(pk=membership_id).update(
                        status="pending", updated_at=timezone.now()
                    )
            messages.error(request, "پذیرش دعوت ثبت نشد؛ همگام‌سازی پرونده تعمیرکار کامل نشد و عضویت به حالت انتظار برگشت.")
            return redirect("saas:account_home")

        if membership_status == "active":
            event = "technician_invite_accepted" if result.get("status") == "created" else "technician_membership_reconciled"
            text = f"{technician_name} همکاری را تأیید کرد و پرونده تعمیرکار در {organization_name} همگام شد."
            if result.get("status") in {"created", "relinked"}:
                messages.success(request, f"عضویت شما در {organization_name} فعال و پرونده تعمیرکار قابل ارجاع شد.")
            else:
                messages.info(request, "عضویت فعال است و پرونده تعمیرکار در فهرست و ارجاع‌ها قابل استفاده است.")

        append_technician_relationship_alert(
            organization_id,
            event=event,
            message=text,
            actor=request.user,
            technician_user=request.user,
        )

    elif action == "reject":
        if membership_status != "pending":
            messages.error(request, "فقط دعوت در انتظار را می‌توان رد کرد.")
            return redirect("saas:account_home")
        set_technician_membership_status(organization_id, request.user.id, "inactive")
        with public_schema_context(), transaction.atomic():
            OrganizationMembership.objects.filter(pk=membership_id).update(
                status="removed",
                updated_at=timezone.now(),
            )
        append_technician_relationship_alert(
            organization_id,
            event="technician_invite_rejected",
            message=f"{technician_name} دعوت همکاری را رد کرد.",
            actor=request.user,
            technician_user=request.user,
        )
        messages.info(request, "دعوت عضویت رد شد.")

    elif action == "disconnect":
        if membership_status != "active":
            messages.error(request, "این همکاری فعال نیست.")
            return redirect("saas:account_home")
        if request.POST.get("confirm_disconnect") != "on":
            messages.error(request, "برای قطع همکاری باید حفظ سوابق و توقف ارجاع‌های جدید را تأیید کنید.")
            return redirect("saas:account_home")
        with tenant_schema_context(organization_schema):
            open_count = RepairIssueCost.all_objects.filter(
                technician__organization_id=organization_id,
                technician__user_id=request.user.id,
                repair__status__in=["received", "waiting_coordination", "waiting_part", "checking", "repairing"],
            ).values("repair_id").distinct().count()
            # Historical repair rows remain in the workshop schema.  The
            # operational identity is disabled after this count is captured.
        set_technician_membership_status(organization_id, request.user.id, "inactive")
        with public_schema_context(), transaction.atomic():
            OrganizationMembership.objects.filter(pk=membership_id).update(
                status="removed",
                updated_at=timezone.now(),
            )
        append_technician_relationship_alert(
            organization_id,
            event="technician_disconnected",
            message=(
                f"{technician_name} همکاری خود را با تعمیرگاه قطع کرد. "
                f"سوابق قبلی حفظ شد و {open_count} پذیرش باز نیازمند بررسی و ارجاع مجدد است."
            ),
            actor=request.user,
            technician_user=request.user,
        )
        messages.success(request, f"همکاری با {organization_name} قطع شد. سوابق قبلی شما حفظ شده است.")

    return redirect("saas:account_home")


@platform_admin_required
def superadmin_dashboard(request):
    ensure_default_plans()
    now = timezone.now()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "approve_saas_invoice":
            invoice = get_object_or_404(SaasPurchaseInvoice.objects.select_related("organization", "module", "plan"), pk=request.POST.get("invoice_id"))
            with transaction.atomic():
                _activate_saas_invoice(
                    invoice,
                    paid_by=request.user,
                    gateway_note=(request.POST.get("approve_note") or "تأیید دستی توسط سوپرادمین").strip(),
                    settled_status="manual_approved",
                    audit_action="saas_invoice_manual_approved",
                )
                PlatformAuditLog.objects.create(actor=request.user, action="saas_invoice_manual_approved", organization=invoice.organization, description=f"فاکتور {invoice.title} به‌صورت دستی تأیید شد.", ip_address=client_ip(request))
            messages.success(request, "فاکتور دستی تأیید شد و دسترسی یا شارژ مرتبط فعال شد.")
            return redirect("saas:dashboard")
        ad_response = handle_platform_ad_post(request, "saas:dashboard")
        if ad_response:
            return ad_response
    now = timezone.now()
    organizations = Organization.objects.annotate(member_count=Count("memberships")).order_by("-created_at")
    professional_profiles = AccountProfile.objects.filter(user__is_active=True).exclude(public_role__in=["individual", "workshop_staff", "platform_admin"])
    professional_total = professional_profiles.count()
    professional_active = professional_profiles.filter(status="active").count()
    conversion_rate = round((professional_active / professional_total) * 100) if professional_total else 0
    expiring_soon = Subscription.objects.filter(
        status__in=["active", "trial"], starts_at__lte=now,
        ends_at__gte=now, ends_at__lte=now + timedelta(days=7),
    ).count()
    plan_mix = list(
        Subscription.objects.filter(status__in=["active", "trial"], starts_at__lte=now, ends_at__gte=now)
        .values("plan__name")
        .annotate(total=Count("id"))
        .order_by("-total")[:6]
    )
    max_plan_total = max([row["total"] for row in plan_mix], default=1)
    for row in plan_mix:
        row["percent"] = round((row["total"] / max_plan_total) * 100)
    role_counts = dict(
        AccountProfile.objects.filter(public_role__in=SAAS_PUBLIC_ROLE_VALUES)
        .values_list("public_role")
        .annotate(total=Count("id"))
    )
    role_distribution = [
        {"value": value, "label": label, "count": role_counts.get(value, 0)}
        for value, label in SAAS_PUBLIC_ROLE_CHOICES
    ]
    context = {
        "organization_count": organizations.count(),
        "active_organization_count": organizations.filter(status__in=["active", "trial"]).count(),
        "trial_organization_count": organizations.filter(status="trial").count(),
        "suspended_organization_count": organizations.filter(status="suspended").count(),
        "pending_count": AccountProfile.objects.filter(status="pending").count(),
        "active_user_count": AccountProfile.objects.filter(status="active", user__is_active=True).count(),
        "subscription_count": Subscription.objects.filter(
            status__in=["active", "trial"], starts_at__lte=now, ends_at__gte=now
        ).count(),
        "monthly_revenue": _platform_financial_report()["totals"]["sales"],
        "conversion_rate": conversion_rate,
        "expiring_soon": expiring_soon,
        "plan_mix": plan_mix,
        "recent_profiles": AccountProfile.objects.select_related("user").order_by("-created_at")[:8],
        "role_distribution": role_distribution,
        "recent_organizations": organizations[:8],
        "recent_logs": PlatformAuditLog.objects.select_related("actor", "target_user", "organization")[:10],
        "purchase_invoices": SaasPurchaseInvoice.objects.select_related("organization", "module", "plan", "purchased_by").order_by("-created_at")[:4],
        "open_purchase_invoices": SaasPurchaseInvoice.objects.select_related("organization", "module", "plan", "purchased_by").filter(status="pending_payment").order_by("-created_at")[:4],
        "purchase_invoice_count": SaasPurchaseInvoice.objects.count(),
        "pending_purchase_invoice_count": SaasPurchaseInvoice.objects.filter(status="pending_payment").count(),
        "part_market_report": _platform_part_market_report(),
        "operational_report": _platform_operational_report(),
        "financial_report": _platform_financial_report(),
        "urgent_tickets": SupportTicket.objects.select_related("organization", "created_by").filter(
            priority="urgent", status__in=[SupportTicket.STATUS_OPEN, SupportTicket.STATUS_PENDING_ADMIN]
        ).order_by("-last_message_at")[:5],
        "ssl_status": platform_ssl_status(),
    }
    context.update(platform_ads_context(now, limit=6))
    return render(request, "saas/dashboard.html", context)


@platform_admin_required
def online_repair_reports(request):
    """Read-only cross-platform report for online repair inquiry lifecycles."""
    query = normalize_digits(request.GET.get("q", "")).strip()[:120]
    status = (request.GET.get("status") or "").strip()
    organization_id = (request.GET.get("organization") or "").strip()
    start_jalali = (request.GET.get("start_jalali") or "").strip()[:12]
    end_jalali = (request.GET.get("end_jalali") or "").strip()[:12]
    if not start_jalali and not end_jalali:
        end_jalali = format_jalali_date(timezone.localdate())
        start_jalali = format_jalali_date(timezone.localdate() - timedelta(days=29))
    start_date = parse_jalali_date(start_jalali) if start_jalali else None
    end_date = parse_jalali_date(end_jalali) if end_jalali else None
    error = ""
    if start_jalali and not start_date:
        error = "تاریخ شروع معتبر نیست؛ از تقویم شمسی انتخاب کنید."
    elif end_jalali and not end_date:
        error = "تاریخ پایان معتبر نیست؛ از تقویم شمسی انتخاب کنید."
    elif start_date and end_date and start_date > end_date:
        error = "تاریخ شروع باید پیش از تاریخ پایان باشد."

    organizations = list(
        Organization.objects.filter(organization_type=Organization.TYPE_WORKSHOP)
        .exclude(schema_name="")
        .only("id", "name", "schema_name", "city")
        .order_by("name")[:1000]
    )
    valid_statuses = {key for key, _label in OnlineRepairLead.STATUS}
    if status not in valid_statuses:
        status = ""
    if organization_id and not organization_id.isdigit():
        organization_id = ""

    report = {
        "total": 0,
        "active_three_days": 0,
        "offers_three_days": 0,
        "selected_workshop": 0,
        "converted": 0,
    }
    rows = []
    status_counts = []
    schema_error = ""
    now = timezone.now()
    cutoff = now - timedelta(days=3)
    with public_schema_context():
        central_org = Organization.objects.filter(is_default=True).only("id", "schema_name").first()
    if not central_org:
        schema_error = "شِمای مرکزی استعلام‌های آنلاین در تنظیمات سامانه پیدا نشد."
    else:
        marketplace_schema = operational_schema_for_organization(central_org) or central_org.schema_name
        try:
            with _schema_context_for(marketplace_schema):
                all_leads = OnlineRepairLead.all_objects.all()
                active_leads = all_leads.filter(
                    status__in=["proposal_open", "priced", "customer_notified", "matched"],
                ).filter(
                    Q(published_at__gte=cutoff, published_at__lte=now)
                    | Q(published_at__isnull=True, created_at__gte=cutoff, created_at__lte=now)
                )
                report = {
                    "total": all_leads.count(),
                    "active_three_days": active_leads.count(),
                    "offers_three_days": OnlineRepairOffer.objects.filter(created_at__gte=cutoff).count(),
                    "selected_workshop": OnlineRepairConnection.all_objects.filter(
                        status="active", lead__status="matched"
                    ).count(),
                    "converted": all_leads.filter(status__in=["converted", "customer_repaired"]).count(),
                }
                status_labels = dict(OnlineRepairLead.STATUS)
                status_counts = [
                    {"label": status_labels.get(item["status"], item["status"]), "total": item["total"]}
                    for item in all_leads.values("status").annotate(total=Count("id")).order_by("status")
                ]
                leads = all_leads.prefetch_related(
                    Prefetch(
                        "connections",
                        queryset=OnlineRepairConnection.all_objects.filter(status="active").select_related("workshop"),
                        to_attr="_active_connections",
                    )
                ).order_by("-created_at", "-id")
                if status:
                    leads = leads.filter(status=status)
                if organization_id:
                    leads = leads.filter(
                        Q(workshop_offers__workshop_id=int(organization_id))
                        | Q(connections__workshop_id=int(organization_id))
                    ).distinct()
                if query:
                    query_filter = (
                        Q(tracking_code__icontains=query)
                        | Q(customer_name__icontains=query)
                        | Q(device_brand__icontains=query)
                        | Q(device_model__icontains=query)
                        | Q(city__icontains=query)
                        | Q(province__icontains=query)
                        | Q(issues_text__icontains=query)
                    )
                    query_digits = only_digits(query)
                    if query_digits:
                        query_filter |= Q(phone__icontains=query_digits)
                    leads = leads.filter(query_filter)
                if start_date:
                    leads = leads.filter(created_at__date__gte=start_date)
                if end_date:
                    leads = leads.filter(created_at__date__lte=end_date)
                if error:
                    leads = leads.none()
                paginator = Paginator(leads, 40)
                page = paginator.get_page(request.GET.get("page"))
                page.object_list = list(
                    page.object_list.prefetch_related(
                        Prefetch(
                            "workshop_offers",
                            queryset=OnlineRepairOffer.objects.select_related("workshop").only(
                                "id", "lead_id", "workshop_id", "final_price_toman",
                                "price_min_toman", "price_max_toman", "status", "created_at",
                                "workshop__name",
                            ).order_by("-created_at"),
                        )
                    )
                )
                for lead in page.object_list:
                    offers = list(lead.workshop_offers.all())
                    prices = [
                        offer.final_price_toman or offer.price_min_toman or offer.price_max_toman
                        for offer in offers
                        if offer.final_price_toman or offer.price_min_toman or offer.price_max_toman
                    ]
                    lead.report_offer_count = len(offers)
                    lead.report_best_price = min(prices) if prices else None
                    active_connection = lead.connection
                    lead.report_selected_workshop = active_connection.workshop if active_connection else None
                    rows.append(lead)
        except Exception:
            logger.exception("Could not build the superadmin online repair report", extra={"schema": marketplace_schema})
            schema_error = "خواندن داده‌های گزارش استعلام آنلاین از شِمای مرکزی با خطا روبه‌رو شد."

    page_query = request.GET.copy()
    page_query.pop("page", None)
    return render(request, "saas/online_repair_reports.html", {
        "page": page if not schema_error else None,
        "rows": rows,
        "report": report,
        "status_counts": status_counts,
        "organizations": organizations,
        "filters": {
            "q": query,
            "status": status,
            "organization": organization_id,
            "start_jalali": start_jalali,
            "end_jalali": end_jalali,
        },
        "status_choices": OnlineRepairLead.STATUS,
        "page_query": page_query.urlencode(),
        "error": error,
        "schema_error": schema_error,
    })


@platform_admin_required
def system_customer_reports(request):
    """Read-only platform report of customer mobile, handset and coarse demographics."""
    from customers.models import Customer
    from .models import OrganizationMembership
    from .tenant_customer_reports import collect_customer_report_rows

    def fa_digits_to_ascii(value):
        return normalize_digits(value or "")

    phone_filter = only_digits(fa_digits_to_ascii(request.GET.get("phone", "")))[:15]
    brand_filter = (request.GET.get("brand") or "").strip()[:80]
    model_filter = (request.GET.get("model") or "").strip()[:80]
    province_filter = (request.GET.get("province") or "").strip()[:80]
    city_filter = (request.GET.get("city") or "").strip()[:80]
    try:
        min_repairs_filter = max(1, min(100, int(normalize_digits(request.GET.get("min_repairs") or "1"))))
    except (TypeError, ValueError):
        min_repairs_filter = 1
    organization_filter = only_digits(normalize_digits(request.GET.get("organization", "")))[:12]
    scope = (request.GET.get("scope") or "all_customers").strip()
    if scope not in {"all_customers", "workshop_customers", "workshop_roles"}:
        scope = "all_customers"
    gender_filter = (request.GET.get("gender") or "").strip()
    if gender_filter not in {key for key, _label in Customer.GENDER_CHOICES}:
        gender_filter = ""
    filters = {"phone": phone_filter, "brand": brand_filter, "model": model_filter, "gender": gender_filter,
               "province": province_filter, "city": city_filter, "organization": organization_filter,
               "scope": scope, "min_repairs": min_repairs_filter}
    query_params = request.GET.copy()
    query_params.pop("page", None)
    query_params.pop("export", None)
    error = ""
    tenant_errors = 0
    rows = []
    all_organizations = list(Organization.objects.filter(
        organization_type=Organization.TYPE_WORKSHOP,
    ).exclude(schema_name="").filter(metadata__archived_duplicate__isnull=True).order_by("id")[:1000])
    organizations = all_organizations
    if scope != "all_customers" and organization_filter.isdigit() and organization_filter:
        organizations = [item for item in all_organizations if item.pk == int(organization_filter)]
        if not organizations:
            error = "تعمیرگاه انتخاب‌شده معتبر نیست."
    elif scope == "workshop_customers":
        error = "برای گزارش مشتریان یک تعمیرگاه، ابتدا تعمیرگاه را انتخاب کنید."
        organizations = []
    role_rows = []
    if scope == "workshop_roles":
        membership_counts = OrganizationMembership.objects.filter(
            organization__in=all_organizations, status="active"
        ).values("organization_id", "role").annotate(total=Count("id"))
        role_labels = dict(OrganizationMembership.ROLE_CHOICES)
        counts_by_org = {}
        for item in membership_counts:
            counts_by_org.setdefault(item["organization_id"], []).append({
                "role": role_labels.get(item["role"], item["role"]), "count": item["total"]
            })
        role_rows = [{"name": org.name, "city": org.city or "-", "roles": counts_by_org.get(org.pk, [])}
                     for org in organizations]
        role_rows = [row for row in role_rows if row["roles"]]
    elif not error:
      try:
        customer_cache_key = "platform-customer-report-v2:" + hashlib.sha256(
            repr((scope, organization_filter if scope == "workshop_customers" else "", phone_filter,
                  brand_filter, model_filter, gender_filter, province_filter, city_filter)).encode("utf-8")
        ).hexdigest()
        cached_customers = cache.get(customer_cache_key)
        if cached_customers is not None:
            raw_rows, tenant_errors = cached_customers
        else:
            raw_rows, tenant_errors = collect_customer_report_rows(
                organizations, phone=phone_filter, brand=brand_filter, model=model_filter, gender=gender_filter,
                province=province_filter, city=city_filter,
            )
            cache.set(customer_cache_key, (raw_rows, tenant_errors), 60)
        deduplicated = {}
        for raw in raw_rows:
            phone = normalize_digits(raw.get("phone") or "").strip()
            phone_digits = only_digits(phone)
            if phone_digits.startswith("0098") and len(phone_digits) == 14:
                phone_digits = "0" + phone_digits[4:]
            elif phone_digits.startswith("98") and len(phone_digits) == 12:
                phone_digits = "0" + phone_digits[2:]
            if len(phone_digits) != 11 or not phone_digits.startswith("09"):
                continue
            current = deduplicated.get(phone_digits)
            models = {item.strip() for item in (raw.get("models") or "").split("،") if item.strip()}
            if current is None:
                current = {"phone": phone_digits, "brands": set(), "models": set(), "repair_count": 0, "latest_activity": None,
                           "gender": "", "province": "", "city": "", "is_colleague": False}
                deduplicated[phone_digits] = current
            current["models"].update(models)
            current["repair_count"] += int(raw.get("repair_count") or 0)
            current["brands"].update(item.strip() for item in (raw.get("brands") or "").split("،") if item.strip())
            current["is_colleague"] = current["is_colleague"] or bool(raw.get("is_colleague"))
            activity = raw.get("latest_activity")
            if current["latest_activity"] is None or (activity and activity > current["latest_activity"]):
                current["latest_activity"] = activity
                current["gender"] = raw.get("gender") or ""
                current["province"] = raw.get("province") or ""
                current["city"] = raw.get("city") or ""
        gender_labels = dict(Customer.GENDER_CHOICES)
        rows = [
            {**item, "models": "همکار" if item["is_colleague"] else "، ".join(sorted(item["models"])),
             "brands": "-" if item["is_colleague"] else "، ".join(sorted(item["brands"])),
             "gender_label": gender_labels.get(item["gender"], "-")}
            for item in deduplicated.values()
        ]
        rows = [row for row in rows if int(row.get("repair_count") or 0) >= min_repairs_filter]
        rows.sort(key=lambda item: (item["latest_activity"].timestamp() if item["latest_activity"] else 0, item["phone"]), reverse=True)
      except Exception:
        logger.warning("Platform customer report failed", exc_info=True)
        error = "خواندن گزارش مشتریان فعلاً ممکن نشد؛ تنظیمات شِما یا دسترسی پایگاه داده را بررسی کنید."
        rows = []

    if scope != "workshop_roles" and request.GET.get("export") == "vcf" and not error:
        def vcf_escape(value):
            return str(value or "").replace("\\", "\\\\").replace(";", r"\;").replace(",", r"\,").replace("\r", "").replace("\n", r"\n")
        lines = []
        for row in rows[:10000]:
            details = [part for part in (
                f"مدل: {row['models']}" if row["models"] else "",
                f"تعداد پذیرش: {row['repair_count']}",
                f"جنسیت: {row['gender_label']}" if row["gender_label"] != "-" else "",
                f"استان: {row['province']}" if row["province"] else "",
                f"شهرستان: {row['city']}" if row["city"] else "",
            ) if part]
            lines.extend(("BEGIN:VCARD", "VERSION:3.0", f"FN:{row['phone']}",
                          f"TEL;TYPE=CELL:{row['phone']}", f"NOTE:{vcf_escape(' | '.join(details))}", "END:VCARD"))
        response = HttpResponse("\r\n".join(lines) + ("\r\n" if lines else ""), content_type="text/vcard; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="iranfixit-customers.vcf"'
        if len(rows) > 10000:
            response["X-Export-Truncated"] = "true"
        return response

    page = Paginator(role_rows if scope == "workshop_roles" else rows, 50).get_page(request.GET.get("page"))
    return render(request, "saas/system_customer_reports.html", {
        "page": page, "total": len(role_rows) if scope == "workshop_roles" else len(rows), "filters": filters,
        "organizations": all_organizations,
        "gender_choices": Customer.GENDER_CHOICES, "query_string": query_params.urlencode(), "scope": scope,
        "tenant_errors": tenant_errors, "error": error,
    })


def _coerce_report_json(value, expected_type, default):
    """Normalize PostgreSQL JSON/JSONB values across psycopg/driver configurations."""
    if isinstance(value, expected_type):
        return value
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, expected_type) else default
        except (TypeError, ValueError, json.JSONDecodeError):
            return default
    return default


@platform_admin_required
def system_repair_reports(request):
    """Bounded read-only report over repair admissions in workshop schemas."""
    query = normalize_digits(request.GET.get("q", "")).strip()[:120]
    status = (request.GET.get("status") or "").strip()
    result = (request.GET.get("result") or "").strip()
    organization_id = (request.GET.get("organization") or "").strip()
    start_jalali = (request.GET.get("start_jalali") or "").strip()[:12]
    end_jalali = (request.GET.get("end_jalali") or "").strip()[:12]
    if not start_jalali and not end_jalali:
        end_jalali = format_jalali_date(timezone.localdate())
        start_jalali = format_jalali_date(timezone.localdate() - timedelta(days=29))
    start_date = parse_jalali_date(start_jalali) if start_jalali else None
    end_date = parse_jalali_date(end_jalali) if end_jalali else None
    error = ""
    if start_jalali and not start_date:
        error = "تاریخ شروع معتبر نیست؛ از تقویم شمسی انتخاب کنید."
    elif end_jalali and not end_date:
        error = "تاریخ پایان معتبر نیست؛ از تقویم شمسی انتخاب کنید."
    elif start_date and end_date and start_date > end_date:
        error = "تاریخ شروع باید پیش از تاریخ پایان باشد."

    valid_statuses = {key for key, _label in Repair.STATUS}
    valid_results = {key for key, _label in Repair.RESULT}
    if status not in valid_statuses:
        status = ""
    if result not in valid_results:
        result = ""
    if organization_id and not organization_id.isdigit():
        organization_id = ""

    organizations_qs = Organization.objects.filter(organization_type=Organization.TYPE_WORKSHOP).exclude(
        schema_name=""
    ).filter(metadata__archived_duplicate__isnull=True)
    if organization_id:
        organizations_qs = organizations_qs.filter(pk=int(organization_id))
    organizations = list(organizations_qs.only("id", "name", "schema_name", "city").order_by("name")[:1000])
    summary = {"total": 0, "open": 0, "success": 0, "failed": 0}
    status_totals = Counter()
    result_totals = Counter()
    organization_totals = []
    rows = []
    matched_total = 0
    tenant_errors = 0
    per_tenant_limit = 40
    import hashlib
    report_cache_key = "platform-system-repair-report-v3:" + hashlib.sha256(
        repr((query, status, result, organization_id, start_date, end_date, error)).encode("utf-8")
    ).hexdigest()
    try:
        cached_report = cache.get(report_cache_key)
    except Exception:
        cached_report = None
    if cached_report is None and getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.vendor == "postgresql":
        if error:
            cached_report = (summary, status_totals, result_totals, organization_totals, rows, matched_total, tenant_errors)
        else:
            from types import SimpleNamespace
            from .tenant_repair_reports import collect_system_repair_rows
            start_at = timezone.make_aware(datetime.combine(start_date, time.min)) if start_date else None
            end_at = timezone.make_aware(datetime.combine(end_date + timedelta(days=1), time.min)) if end_date else None
            raw_rows, tenant_errors = collect_system_repair_rows(
                organizations, query=query, query_digits=only_digits(query), start_date=start_at,
                end_date=end_at, status=status, result=result, per_tenant_limit=per_tenant_limit,
            )
            organization_by_id = {item.id: item for item in organizations}
            status_labels = dict(Repair.STATUS)
            result_labels = dict(Repair.RESULT)
            from django.utils.dateparse import parse_datetime
            def report_datetime(value):
                if isinstance(value, str):
                    return parse_datetime(value)
                return value
            for item in raw_rows:
                summary["total"] += int(item.get("total") or 0)
                summary["open"] += int(item.get("open_count") or 0)
                summary["success"] += int(item.get("success_count") or 0)
                summary["failed"] += int(item.get("failed_count") or 0)
                matched_total += int(item.get("matched_total") or 0)
                if item.get("total"):
                    organization_totals.append({"name": item.get("organization_name") or "", "total": int(item["total"])})
                status_counts = _coerce_report_json(item.get("status_counts"), dict, {})
                result_counts = _coerce_report_json(item.get("result_counts"), dict, {})
                report_rows = _coerce_report_json(item.get("report_rows"), list, [])
                for key, value in status_counts.items():
                    status_totals[key] += int(value or 0)
                for key, value in result_counts.items():
                    result_totals[key] += int(value or 0)
                org = organization_by_id.get(int(item.get("organization_id") or 0))
                if not org:
                    continue
                for raw in report_rows:
                    customer = SimpleNamespace(name=raw.get("customer_name") or "", phone=raw.get("customer_phone") or "", city=raw.get("customer_city") or "")
                    device = SimpleNamespace(brand=raw.get("brand") or "", model=raw.get("model") or "", marketing_name=raw.get("marketing_name") or "", imei=raw.get("imei") or "", customer=customer)
                    repair = SimpleNamespace(
                        id=raw.get("id"), code=raw.get("code") or "", problem=raw.get("problem") or "",
                        status=raw.get("status") or "", repair_result=raw.get("repair_result") or "",
                        result_note=raw.get("result_note") or "",
                        estimated_customer_cost=raw.get("estimated_customer_cost") or 0,
                        estimated_workshop_cost=raw.get("estimated_workshop_cost") or 0,
                        created_at=report_datetime(raw.get("created_at")),
                        updated_at=report_datetime(raw.get("updated_at")),
                        delivered_at=report_datetime(raw.get("delivered_at")), device=device, report_organization=org,
                        get_status_display=status_labels.get(raw.get("status"), raw.get("status") or "-"),
                        get_repair_result_display=result_labels.get(raw.get("repair_result"), raw.get("repair_result") or "-"),
                    )
                    rows.append(repair)
            cached_report = (summary, status_totals, result_totals, organization_totals, rows, matched_total, tenant_errors)
    if cached_report:
        (summary, status_totals, result_totals, organization_totals,
         rows, matched_total, tenant_errors) = cached_report
        organizations_to_scan = ()
    else:
        organizations_to_scan = organizations
    for org in organizations_to_scan:
        try:
            schema_name = operational_schema_for_organization(org) or org.schema_name
            with _schema_context_for(schema_name):
                base = Repair.all_objects.filter(organization_id=org.id)
                if start_date:
                    base = base.filter(created_at__date__gte=start_date)
                if end_date:
                    base = base.filter(created_at__date__lte=end_date)
                if query:
                    query_filter = (
                        Q(code__icontains=query)
                        | Q(device__brand__icontains=query)
                        | Q(device__model__icontains=query)
                        | Q(device__marketing_name__icontains=query)
                        | Q(device__customer__name__icontains=query)
                    )
                    query_digits = only_digits(query)
                    if query_digits:
                        query_filter |= Q(device__imei__icontains=query_digits) | Q(
                            device__customer__phone__icontains=query_digits
                        )
                    base = base.filter(query_filter)
                if error:
                    base = base.none()
                counts = base.aggregate(
                    total=Count("id"),
                    open=Count("id", filter=~Q(status__in=["delivered", "returned"])),
                    success=Count("id", filter=Q(repair_result="success")),
                    failed=Count("id", filter=Q(repair_result="failed")),
                )
                summary["total"] += counts["total"] or 0
                summary["open"] += counts["open"] or 0
                summary["success"] += counts["success"] or 0
                summary["failed"] += counts["failed"] or 0
                for item in base.values("status").annotate(total=Count("id")):
                    status_totals[item["status"]] += item["total"]
                for item in base.values("repair_result").annotate(total=Count("id")):
                    result_totals[item["repair_result"]] += item["total"]
                tenant_total = counts["total"] or 0
                if tenant_total:
                    organization_totals.append({"name": org.name, "total": tenant_total})
                filtered = base
                if status:
                    filtered = filtered.filter(status=status)
                if result:
                    filtered = filtered.filter(repair_result=result)
                matched_total += filtered.count() if status or result else tenant_total
                for repair in filtered.select_related("device", "device__customer").order_by(
                    "-created_at", "-id"
                )[:per_tenant_limit]:
                    repair.report_organization = org
                    rows.append(repair)
        except Exception:
            tenant_errors += 1
            logger.warning(
                "Skipping inaccessible schema in system repair reports",
                extra={"organization_id": org.id, "schema": org.schema_name},
            )

    if not cached_report:
        try:
            cache.set(report_cache_key, (
                summary, status_totals, result_totals, organization_totals,
                rows, matched_total, tenant_errors,
            ), 45)
        except Exception:
            pass
    full_detail_report = False
    if organization_id and organizations:
        # A selected workshop gets complete, ordinary pagination. The all-shop
        # overview remains bounded to a recent sample per tenant for safety.
        detail_org = organizations[0]
        try:
            schema_name = operational_schema_for_organization(detail_org) or detail_org.schema_name
            with _schema_context_for(schema_name):
                detail_qs = Repair.all_objects.filter(organization_id=detail_org.id)
                if start_date:
                    detail_qs = detail_qs.filter(created_at__date__gte=start_date)
                if end_date:
                    detail_qs = detail_qs.filter(created_at__date__lte=end_date)
                if query:
                    search_filter = (
                        Q(code__icontains=query) | Q(device__brand__icontains=query)
                        | Q(device__model__icontains=query) | Q(device__marketing_name__icontains=query)
                        | Q(device__customer__name__icontains=query)
                    )
                    if only_digits(query):
                        search_filter |= Q(device__imei__icontains=only_digits(query)) | Q(
                            device__customer__phone__icontains=only_digits(query)
                        )
                    detail_qs = detail_qs.filter(search_filter)
                if status:
                    detail_qs = detail_qs.filter(status=status)
                if result:
                    detail_qs = detail_qs.filter(repair_result=result)
                detail_paginator = Paginator(
                    detail_qs.select_related("device", "device__customer").order_by("-created_at", "-id"), 40
                )
                page = detail_paginator.get_page(request.GET.get("page"))
                rows = list(page.object_list)
                for repair in rows:
                    repair.report_organization = detail_org
            full_detail_report = True
        except Exception:
            logger.warning("Complete workshop detail report failed", exc_info=True)
            error = "فهرست کامل این تعمیرگاه فعلاً خوانده نشد؛ فیلترها را بررسی و دوباره تلاش کنید."
            rows = []
            page = Paginator([], 40).get_page(1)
    else:
        rows.sort(key=lambda item: (item.created_at, item.id), reverse=True)
        paginator = Paginator(rows, 40)
        page = paginator.get_page(request.GET.get("page"))
    organization_totals.sort(key=lambda item: item["total"], reverse=True)
    organization_totals = organization_totals[:8]
    max_org_total = max((item["total"] for item in organization_totals), default=1)
    for item in organization_totals:
        item["percent"] = max(2, round(item["total"] * 100 / max_org_total))
    status_labels = dict(Repair.STATUS)
    result_labels = dict(Repair.RESULT)
    page_query = request.GET.copy()
    page_query.pop("page", None)
    return render(request, "saas/system_repair_reports.html", {
        "page": page,
        "rows": page.object_list,
        "summary": summary,
        "status_distribution": [
            {"label": status_labels.get(key, key), "total": value}
            for key, value in status_totals.most_common()
        ],
        "result_distribution": [
            {"label": result_labels.get(key, key), "total": value}
            for key, value in result_totals.most_common()
        ],
        "organization_totals": organization_totals,
        "organizations": Organization.objects.filter(
            organization_type=Organization.TYPE_WORKSHOP
        ).exclude(schema_name="").only("id", "name").order_by("name")[:1000],
        "filters": {
            "q": query,
            "status": status,
            "result": result,
            "organization": organization_id,
            "start_jalali": start_jalali,
            "end_jalali": end_jalali,
        },
        "status_choices": Repair.STATUS,
        "result_choices": Repair.RESULT,
        "page_query": page_query.urlencode(),
        "total_filtered": matched_total,
        "display_limit_per_workshop": per_tenant_limit,
        "full_detail_report": full_detail_report,
        "tenant_errors": tenant_errors,
        "error": error,
    })


@platform_admin_required
def migration_center(request):
    """Superadmin URL for the same importer used by the verified local bundle."""
    from repairs.migration_views import manual_migration
    return manual_migration(request)


@platform_admin_required
def admin_online_requests(request):
    """Cross-tenant tracking view for online repair requests."""
    query = normalize_digits(request.GET.get("q", "")).strip()
    status = (request.GET.get("status") or "").strip()
    organization_id = (request.GET.get("organization") or "").strip()
    rows = []
    tenant_errors = 0
    organizations = Organization.objects.exclude(schema_name="").only("id", "name", "schema_name").order_by("name")
    if organization_id.isdigit():
        organizations = organizations.filter(pk=int(organization_id))
    for organization in organizations:
        try:
            with _schema_context_for(organization.schema_name):
                leads = OnlineRepairLead.objects.all().order_by("-created_at")
                if status:
                    leads = leads.filter(status=status)
                if query:
                    leads = leads.filter(
                        Q(tracking_code__icontains=query)
                        | Q(phone__icontains=only_digits(query))
                        | Q(customer_name__icontains=query)
                        | Q(device_brand__icontains=query)
                        | Q(device_model__icontains=query)
                    )
                offer_counts = {
                    row["lead_id"]: row["total"]
                    for row in (
                        OnlineRepairOffer.objects.filter(lead_id__in=leads.values("id")[:250])
                        .values("lead_id")
                        .annotate(total=Count("id"))
                    )
                }
                for lead in leads[:250]:
                    rows.append({
                        "organization": organization,
                        "id": lead.id,
                        "tracking_code": lead.tracking_code,
                        "customer_name": lead.customer_name,
                        "phone": lead.phone,
                        "device": " ".join(value for value in [lead.device_brand, lead.device_marketing_name or lead.device_model] if value),
                        "status": lead.status,
                        "status_display": lead.get_status_display(),
                        "offers": offer_counts.get(lead.id, 0),
                        "created_at": lead.created_at,
                        "published_at": lead.published_at,
                    })
        except Exception:
            tenant_errors += 1
    rows.sort(key=lambda row: row["created_at"], reverse=True)
    paginator = Paginator(rows, 40)
    page = paginator.get_page(request.GET.get("page"))
    return render(request, "saas/online_requests.html", {
        "page": page,
        "rows": page.object_list,
        "tenant_errors": tenant_errors,
        "organizations": Organization.objects.exclude(schema_name="").order_by("name"),
        "filters": {"q": query, "status": status, "organization": organization_id},
        "status_choices": OnlineRepairLead.STATUS,
    })


@platform_admin_required
def stolen_phones(request):
    q = normalize_digits(request.GET.get("q", "")).strip()
    status = request.GET.get("status", "").strip()
    sighting_status = request.GET.get("sighting", "open").strip()
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action in {"reward_approve", "reward_paid"}:
            with public_schema_context():
                escrow = get_object_or_404(TheftRewardEscrow, public_id=request.POST.get("escrow_public_id"))
                if action == "reward_approve":
                    if escrow.status != "claimed" or not escrow.finder_sighting_id:
                        messages.error(request, "جایزه فقط بعد از ثبت درخواست معتبر یابنده قابل تأیید است.")
                    else:
                        escrow.status = "approved"
                        escrow.approved_by = request.user
                        escrow.approved_at = timezone.now()
                        escrow.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
                        PlatformAuditLog.objects.create(
                            actor=request.user,
                            action="theft_reward_approved",
                            organization=escrow.organization,
                            description=f"جایزه {int(escrow.reward_amount_toman):,} تومان برای IMEI {escrow.imei} تأیید شد.",
                            ip_address=client_ip(request),
                        )
                        messages.success(request, "جایزه برای پرداخت به یابنده تأیید شد.")
                else:
                    payout_reference = normalize_digits(request.POST.get("payout_reference", "")).strip()[:180]
                    if escrow.status != "approved":
                        messages.error(request, "ابتدا جایزه را تأیید کنید.")
                    elif len(payout_reference) < 4:
                        messages.error(request, "شماره پیگیری انتقال وجه را وارد کنید.")
                    else:
                        escrow.status = "paid"
                        escrow.payout_reference = payout_reference
                        escrow.paid_at = timezone.now()
                        escrow.save(update_fields=["status", "payout_reference", "paid_at", "updated_at"])
                        PlatformAuditLog.objects.create(
                            actor=request.user,
                            action="theft_reward_paid",
                            organization=escrow.organization,
                            description=f"پرداخت جایزه IMEI {escrow.imei} با مرجع {payout_reference} ثبت شد.",
                            ip_address=client_ip(request),
                        )
                        messages.success(request, "پرداخت جایزه با شماره پیگیری ثبت شد.")
            return redirect("saas:stolen_phones")

        org = get_object_or_404(Organization, pk=request.POST.get("organization_id"))
        with _schema_context_for(org.schema_name):
            if action in {"toggle_active", "approve_report", "reject_report"}:
                report = get_object_or_404(ImeiReport, pk=request.POST.get("report_id"), report_type=ImeiReport.THEFT)
                if action == "approve_report":
                    report.approval_status = "approved"
                    report.is_active = True
                    report.approved_by = request.user
                    report.approved_at = timezone.now()
                    report.rejection_reason = ""
                    report.save(update_fields=["approval_status", "is_active", "approved_by", "approved_at", "rejection_reason"])
                    messages.success(request, "گزارش سرقت تأیید و هشدار IMEI فعال شد.")
                elif action == "reject_report":
                    report.approval_status = "rejected"
                    report.is_active = False
                    report.rejection_reason = normalize_digits(request.POST.get("review_note", "")).strip()[:1500]
                    report.save(update_fields=["approval_status", "is_active", "rejection_reason"])
                    messages.success(request, "گزارش رد شد و هشدار آن فعال نیست.")
                else:
                    report.is_active = not report.is_active
                    report.save(update_fields=["is_active"])
                    messages.success(request, "وضعیت هشدار سرقت تغییر کرد.")
            elif action in {"sighting_reviewed", "sighting_closed", "sighting_open"}:
                sighting = get_object_or_404(ImeiTheftSighting, pk=request.POST.get("sighting_id"))
                sighting.status = {"sighting_reviewed": "reviewed", "sighting_closed": "closed", "sighting_open": "open"}[action]
                sighting.review_note = normalize_digits(request.POST.get("review_note", "")).strip()[:1500]
                sighting.reviewed_at = timezone.now() if sighting.status != "open" else None
                sighting.save(update_fields=["status", "review_note", "reviewed_at"])
                messages.success(request, "وضعیت گزارش مشاهده گوشی بروزرسانی شد.")
        cache.delete("iranfixit:saas_active_stolen_count:v1")
        return redirect("saas:stolen_phones")

    rows = []
    sightings = []
    active_count = total_count = open_sighting_count = pending_count = tenant_errors = 0
    q_digits = only_digits(q)
    organizations = list(Organization.objects.exclude(schema_name="").only("id", "name", "schema_name").order_by("name"))
    with public_schema_context():
        escrow_qs = TheftRewardEscrow.objects.select_related("organization", "approved_by").filter(reward_amount_toman__gt=0)
        if q:
            escrow_qs = escrow_qs.filter(Q(imei__icontains=q_digits or q) | Q(finder_name__icontains=q) | Q(finder_phone__icontains=q_digits or q) | Q(report_tracking_code__icontains=q))
        all_escrows = list(escrow_qs.order_by("-created_at")[:500])
        escrow_by_report = {(item.tenant_schema, item.report_id): item for item in all_escrows}
        escrow_by_sighting = {(item.tenant_schema, item.finder_sighting_id): item for item in all_escrows if item.finder_sighting_id}
        reward_summary = {
            "funded_total": sum((item.reward_amount_toman for item in all_escrows if item.status in {"funded", "claimed", "approved"}), Decimal("0")),
            "claimed_count": sum(1 for item in all_escrows if item.status == "claimed"),
            "approved_count": sum(1 for item in all_escrows if item.status == "approved"),
            "paid_total": sum((item.reward_amount_toman for item in all_escrows if item.status == "paid"), Decimal("0")),
        }
        for item in all_escrows:
            # Full destination is decrypted only inside the privileged admin request;
            # public and tenant templates never receive this value.
            item.payout_account_full = item.get_payout_account() if item.status in {"claimed", "approved"} else ""

    for org in organizations:
        try:
            schema_name = operational_schema_for_organization(org) or org.schema_name
            with _schema_context_for(schema_name):
                reports = ImeiReport.objects.filter(report_type=ImeiReport.THEFT).select_related("payment_transaction").order_by("-created_at")
                total_count += reports.count()
                active_count += reports.filter(is_active=True).count()
                pending_count += reports.filter(approval_status="pending").count()
                open_sighting_count += ImeiTheftSighting.objects.filter(status="open").count()
                if q:
                    reports = reports.filter(
                        Q(imei__icontains=q_digits or q) | Q(title__icontains=q) | Q(reporter_name__icontains=q)
                        | Q(reporter_phone__icontains=q_digits or q) | Q(device_brand__icontains=q)
                        | Q(device_model__icontains=q) | Q(location_address__icontains=q)
                        | Q(tracking_code__icontains=q) | Q(police_tracking_code__icontains=q)
                        | Q(payment_transaction__order_id__icontains=q)
                        | Q(payment_transaction__reference_id__icontains=q)
                        | Q(payment_transaction__sale_reference_id__icontains=q)
                        | Q(payment_transaction__authority__icontains=q)
                    )
                if status == "active":
                    reports = reports.filter(is_active=True)
                elif status == "inactive":
                    reports = reports.filter(is_active=False)
                for report in reports[:30]:
                    rows.append({
                        "report": report,
                        "organization": org,
                        "payment": getattr(report, "payment_transaction", None),
                        "reward": escrow_by_report.get((schema_name, report.pk)),
                    })

                sighting_qs = ImeiTheftSighting.objects.select_related("report").order_by("-created_at")
                if sighting_status in {"open", "reviewed", "closed"}:
                    sighting_qs = sighting_qs.filter(status=sighting_status)
                if q:
                    sighting_qs = sighting_qs.filter(
                        Q(imei__icontains=q_digits or q) | Q(operator_name__icontains=q)
                        | Q(note__icontains=q) | Q(repair_code__icontains=q_digits or q)
                        | Q(finder_phone__icontains=q_digits or q) | Q(location_address__icontains=q)
                    )
                for sighting in sighting_qs[:30]:
                    sightings.append({
                        "sighting": sighting,
                        "organization": org,
                        "reward": escrow_by_sighting.get((schema_name, sighting.pk)),
                    })
        except Exception:
            tenant_errors += 1
    rows.sort(key=lambda row: row["report"].created_at, reverse=True)
    sightings.sort(key=lambda row: row["sighting"].created_at, reverse=True)
    reward_queue = [item for item in all_escrows if item.status in {"claimed", "approved"}]
    return render(request, "saas/stolen_phones.html", {
        "rows": rows[:120],
        "sightings": sightings[:120],
        "reward_queue": reward_queue[:80],
        "reward_summary": reward_summary,
        "filters": {"q": q, "status": status, "sighting": sighting_status},
        "active_count": active_count,
        "total_count": total_count,
        "open_sighting_count": open_sighting_count,
        "pending_count": pending_count,
        "tenant_errors": tenant_errors,
    })


@platform_admin_required
def auction_reviews(request, scope=None):
    q = normalize_digits(request.GET.get("q", "")).strip()
    scope = (scope or request.GET.get("scope") or "pending").strip()
    explicit_status = (request.GET.get("status") or "").strip()
    status_map = {"pending": "draft", "live": "open"}
    status = explicit_status or status_map.get(scope, "")

    if request.method == "POST":
        org = get_object_or_404(Organization, pk=request.POST.get("organization_id"))
        action = (request.POST.get("action") or "").strip()
        with _schema_context_for(org.schema_name):
            item = get_object_or_404(AuctionItem, pk=request.POST.get("item_id"))

            if action == "set_expert_price":
                raw_amount = normalize_digits(request.POST.get("expert_price", ""))
                cleaned = re.sub(r"[^0-9.]", "", raw_amount)
                try:
                    amount = Decimal(cleaned or "0")
                except (InvalidOperation, ValueError):
                    amount = Decimal("0")
                if amount < 0:
                    messages.error(request, "قیمت کارشناسی نمی‌تواند منفی باشد.")
                else:
                    admin_label = request.user.get_full_name().strip() or request.user.get_username()
                    if amount > 0:
                        item.expert_price = amount
                        item.expert_price_source = "superadmin"
                        item.expert_price_set_by_label = admin_label[:180]
                        item.expert_price_set_at = timezone.now()
                        messages.success(request, "قیمت کارشناسی رسمی سوپرادمین ثبت شد.")
                    elif item.valuation_average > 0:
                        item.expert_price = item.valuation_average
                        item.expert_price_source = "workshop"
                        item.expert_price_set_by_label = "میانگین کارشناسی تعمیرگاه‌ها"
                        item.expert_price_set_at = timezone.now()
                        messages.success(request, "قیمت رسمی حذف و میانگین تعمیرگاه‌ها جایگزین شد.")
                    else:
                        item.expert_price = Decimal("0")
                        item.expert_price_source = "none"
                        item.expert_price_set_by_label = ""
                        item.expert_price_set_at = None
                        messages.success(request, "قیمت کارشناسی حذف شد؛ آگهی با برچسب «قیمت کارشناسی ندارد» قابل انتشار است.")
                    item.save(update_fields=[
                        "expert_price", "expert_price_source", "expert_price_set_by_label",
                        "expert_price_set_at", "updated_at",
                    ])

            elif action == "approve":
                required_image_types = {"imei_screen", "phone_with_box", "box_imei"}
                uploaded_image_types = set(item.images.exclude(image_type="").values_list("image_type", flat=True))
                if not item.theft_check_clear or not item.ownership_confirmed:
                    messages.error(request, "بدون کنترل سرقت و تأیید مالکیت، انتشار مزایده مجاز نیست.")
                elif len(only_digits(item.imei)) != 15 or not item.imei_verified:
                    messages.error(request, "IMEI معتبر و شناسایی‌شده برای انتشار مزایده الزامی است.")
                elif not item.hamta_transfer_confirmed:
                    messages.error(request, "تأیید ثبت دستگاه در همتا و تعهد انتقال مالکیت برای انتشار الزامی است.")
                elif not required_image_types.issubset(uploaded_image_types):
                    messages.error(request, "سه تصویر اجباری IMEI روی گوشی، گوشی با جعبه و برچسب IMEI جعبه کامل نیست.")
                elif item.base_price <= 0:
                    messages.error(request, "قیمت پایه فروشنده برای انتشار الزامی است.")
                else:
                    with public_schema_context():
                        unscored_count = AuctionValuationAssignment.objects.filter(
                            auction_schema_name=org.schema_name,
                            auction_public_id=item.public_id,
                            status="responded",
                            quoted_price__gt=0,
                            quality_score__isnull=True,
                        ).count()
                    if unscored_count:
                        messages.error(
                            request,
                            f"پیش از انتشار، کیفیت {unscored_count} کارشناسی پاسخ‌داده‌شده را از ۱ تا ۵ ستاره امتیاز دهید.",
                        )
                        return redirect(f"{reverse('saas:auction_center')}?scope={scope}")
                    item.status = "open"
                    item.reviewed_by = request.user
                    item.reviewed_at = timezone.now()
                    item.published_at = item.published_at or timezone.now()
                    item.review_note = normalize_digits(request.POST.get("review_note", "")).strip()[:1500]
                    item.save(update_fields=["status", "reviewed_by", "reviewed_at", "published_at", "review_note", "updated_at"])
                    search_text = " ".join([item.device_brand, item.device_model, item.defect_summary, " ".join(item.healthy_parts or [])]).strip()
                    match_count = 0
                    for part in PartRequest.objects.exclude(status__in=["closed", "cancelled"]).select_related("repair")[:500]:
                        haystack = " ".join([part.part_name or "", part.batch_title or "", part.device_brand or "", part.device_model or "", part.note or ""])
                        tokens = [token for token in re.split(r"\s+", search_text) if len(token) >= 3]
                        matched = next((token for token in tokens if token.casefold() in haystack.casefold()), "")
                        if matched:
                            _row, created = AuctionPartMatch.objects.get_or_create(auction=item, part_request=part, organization=org, defaults={"matched_text": matched})
                            match_count += int(created)
                    if match_count:
                        publish([organization_group(org.id)], title="قطعه مشابه در مزایده", message=f"برای {match_count} درخواست قطعه، آیتم مشابه در مزایده پیدا شد.", level="info", link="/panel/auction/", event="auction_part_match")
                    price_note = "با قیمت کارشناسی" if item.expert_price > 0 else "بدون قیمت کارشناسی"
                    messages.success(request, f"مزایده {price_note} تأیید و منتشر شد. {match_count} تطبیق درخواست قطعه ثبت شد.")

            elif action == "reject":
                item.status = "cancelled"
                item.reviewed_by = request.user
                item.reviewed_at = timezone.now()
                item.ended_at = timezone.now()
                item.review_note = normalize_digits(request.POST.get("review_note", "")).strip()[:1500]
                item.save(update_fields=["status", "reviewed_by", "reviewed_at", "ended_at", "review_note", "updated_at"])
                messages.success(request, "درخواست مزایده رد شد.")

        if action == "score_valuation":
            with public_schema_context(), transaction.atomic():
                assignment = get_object_or_404(
                    AuctionValuationAssignment.objects.select_for_update(),
                    public_id=request.POST.get("assignment_id"),
                    auction_schema_name=org.schema_name,
                    auction_public_id=item.public_id,
                )
                score_text = only_digits(request.POST.get("quality_score"))
                score = int(score_text) if score_text else 0
                if score not in range(1, 6):
                    messages.error(request, "امتیاز کارشناسی باید بین ۱ تا ۵ ستاره باشد.")
                elif assignment.status != "responded" or assignment.quoted_price <= 0:
                    messages.error(request, "فقط کارشناسی پاسخ‌داده‌شده قابل امتیازدهی است.")
                else:
                    assignment.quality_score = score
                    assignment.score_note = normalize_digits(request.POST.get("score_note", "")).strip()[:500]
                    assignment.scored_by_label = (request.user.get_full_name().strip() or request.user.get_username())[:180]
                    assignment.scored_at = timezone.now()
                    assignment.save(update_fields=["quality_score", "score_note", "scored_by_label", "scored_at", "updated_at"])
                    messages.success(request, f"امتیاز {score} ستاره برای کارشناسی تعمیرگاه ثبت شد.")

        return redirect(f"{reverse('saas:auction_center')}?scope={scope}")

    rows = []
    tenant_errors = 0
    stats = {"total": 0, "pending": 0, "live": 0, "ended": 0, "sold": 0, "views": 0}
    province_counter = Counter()
    city_counter = Counter()
    for org in Organization.objects.exclude(schema_name="").only("id", "name", "schema_name", "organization_type"):
        try:
            with _schema_context_for(org.schema_name):
                now = timezone.now()
                AuctionItem.objects.filter(status="open", ends_at__isnull=False, ends_at__lte=now).update(status="closed", ended_at=now)
                all_qs = AuctionItem.objects.all()
                stats["total"] += all_qs.count()
                stats["pending"] += all_qs.filter(status="draft").count()
                stats["live"] += all_qs.filter(status="open").count()
                stats["ended"] += all_qs.filter(status__in=["closed", "sold", "cancelled"]).count()
                stats["sold"] += all_qs.filter(status="sold").count()
                stats["views"] += int(all_qs.aggregate(total=Sum("view_count"))["total"] or 0)
                for row in AuctionView.objects.exclude(province="").values("province").annotate(total=Count("id")):
                    province_counter[row["province"]] += row["total"]
                for row in AuctionView.objects.exclude(city="").values("city").annotate(total=Count("id")):
                    city_counter[row["city"]] += row["total"]

                qs = all_qs.select_related("seller_user", "repair").prefetch_related("images").order_by("-updated_at", "-created_at")
                if scope == "ended":
                    qs = qs.filter(status__in=["closed", "sold", "cancelled"])
                elif status:
                    qs = qs.filter(status=status)
                if q:
                    qs = qs.filter(Q(title__icontains=q) | Q(imei__icontains=only_digits(q)) | Q(seller_phone__icontains=only_digits(q)) | Q(device_model__icontains=q) | Q(seller_city__icontains=q) | Q(seller_province__icontains=q))
                for item in qs[:100]:
                    rows.append({"item": item, "organization": org, "assignments": []})
        except Exception:
            tenant_errors += 1

    if rows:
        public_ids = [row["item"].public_id for row in rows]
        with public_schema_context():
            assignments = list(
                AuctionValuationAssignment.objects.filter(auction_public_id__in=public_ids)
                .select_related("assigned_organization")
                .order_by("assigned_organization__name", "created_at")
            )
        by_key = {}
        for assignment in assignments:
            by_key.setdefault((assignment.auction_schema_name, assignment.auction_public_id), []).append(assignment)
        for row in rows:
            row["assignments"] = by_key.get((row["organization"].schema_name, row["item"].public_id), [])

    rows.sort(key=lambda row: row["item"].created_at, reverse=True)
    most_viewed = sorted(rows, key=lambda row: (row["item"].view_count, row["item"].updated_at), reverse=True)[:8]
    return render(request, "saas/auction_reviews.html", {
        "rows": rows[:240],
        "filters": {"q": q, "status": status, "scope": scope},
        "scope": scope,
        "stats": stats,
        "most_viewed": most_viewed,
        "province_stats": province_counter.most_common(12),
        "city_stats": city_counter.most_common(12),
        "tenant_errors": tenant_errors,
    })


@platform_admin_required
def auction_valuation_tracking(request):
    now = timezone.now()
    if request.method == "POST":
        assignment = get_object_or_404(AuctionValuationAssignment, public_id=request.POST.get("assignment_id"))
        action = request.POST.get("action")
        note = normalize_digits(request.POST.get("admin_note", "")).strip()[:500]
        if action == "cancel":
            assignment.status = "cancelled"
            assignment.admin_note = note
            assignment.save(update_fields=["status", "admin_note", "updated_at"])
            messages.warning(request, "ارجاع کارشناسی لغو شد.")
        elif action == "reopen":
            assignment.status = "pending"
            assignment.expires_at = now + timedelta(hours=48)
            assignment.admin_note = note
            assignment.save(update_fields=["status", "expires_at", "admin_note", "updated_at"])
            messages.success(request, "ارجاع برای ۴۸ ساعت بازگشایی شد.")
        return redirect("saas:auction_valuation_tracking")

    AuctionValuationAssignment.objects.filter(
        status="pending", expires_at__isnull=False, expires_at__lte=now
    ).update(status="expired", updated_at=now)
    status = (request.GET.get("status") or "").strip()
    q = normalize_digits(request.GET.get("q", "")).strip()
    city_match = (request.GET.get("city_match") or "").strip()
    qs = AuctionValuationAssignment.objects.select_related("assigned_organization", "responded_by").order_by("-created_at")
    if status:
        qs = qs.filter(status=status)
    if city_match in {"yes", "no"}:
        qs = qs.filter(city_match=(city_match == "yes"))
    if q:
        qs = qs.filter(
            Q(assigned_organization__name__icontains=q)
            | Q(assigned_organization__city__icontains=q)
            | Q(device_snapshot__brand__icontains=q)
            | Q(device_snapshot__model__icontains=q)
            | Q(device_snapshot__imei__icontains=q)
            | Q(auction_schema_name__icontains=q)
        )
    assignments = list(qs[:500])
    grouped = {}
    schema_orgs = {o.schema_name: o for o in Organization.objects.exclude(schema_name="")}
    for assignment in assignments:
        key = (assignment.auction_schema_name, str(assignment.auction_public_id))
        group = grouped.setdefault(key, {
            "schema_name": assignment.auction_schema_name,
            "auction_public_id": assignment.auction_public_id,
            "source_organization": schema_orgs.get(assignment.auction_schema_name),
            "snapshot": assignment.device_snapshot or {},
            "assignments": [],
            "responded": 0,
            "pending": 0,
            "expired": 0,
            "prices": [],
            "scores": [],
            "created_at": assignment.created_at,
        })
        group["assignments"].append(assignment)
        group[assignment.status] = group.get(assignment.status, 0) + 1
        if assignment.status == "responded" and assignment.quoted_price:
            group["prices"].append(assignment.quoted_price)
        if assignment.quality_score:
            group["scores"].append(assignment.quality_score)
        if assignment.created_at < group["created_at"]:
            group["created_at"] = assignment.created_at
    rows = list(grouped.values())
    for row in rows:
        prices = row["prices"]
        row["total"] = len(row["assignments"])
        row["progress_percent"] = int((row["responded"] / row["total"]) * 100) if row["total"] else 0
        row["price_min"] = min(prices) if prices else 0
        row["price_max"] = max(prices) if prices else 0
        row["price_avg"] = (sum(prices) / len(prices)) if prices else 0
        row["score_avg"] = (sum(row["scores"]) / len(row["scores"])) if row["scores"] else 0
        row["score_count"] = len(row["scores"])
    rows.sort(key=lambda row: row["created_at"], reverse=True)
    counts = {
        "all": AuctionValuationAssignment.objects.count(),
        "pending": AuctionValuationAssignment.objects.filter(status="pending").count(),
        "responded": AuctionValuationAssignment.objects.filter(status="responded").count(),
        "expired": AuctionValuationAssignment.objects.filter(status="expired").count(),
        "cancelled": AuctionValuationAssignment.objects.filter(status="cancelled").count(),
    }
    return render(request, "saas/auction_valuation_tracking.html", {
        "rows": rows[:200],
        "counts": counts,
        "filters": {"q": q, "status": status, "city_match": city_match},
        "now": now,
    })


@platform_admin_required
def advertisements(request):
    if request.method == "POST":
        response = handle_platform_ad_post(request, "saas:advertisements")
        if response:
            return response
    return render(request, "saas/advertisements.html", platform_ads_context())


def advertisement_click(request, ad_id):
    ad = get_object_or_404(PlatformAdvertisement, pk=ad_id)
    target_url = normalize_ad_cta_url(ad.cta_url)
    if not target_url:
        return redirect("/")
    now = timezone.localtime(timezone.now())
    organization = getattr(request, "organization", None)
    if not organization and request.user.is_authenticated:
        membership = (
            OrganizationMembership.objects.select_related("organization")
            .filter(user=request.user, is_active=True)
            .order_by("-is_owner", "id")
            .first()
        )
        organization = membership.organization if membership else None
    profile = getattr(request.user, "saas_profile", None) if request.user.is_authenticated else None
    province = (getattr(organization, "province", "") or getattr(profile, "province", "") or "").strip()
    city = (getattr(organization, "city", "") or getattr(profile, "city", "") or "").strip()
    PlatformAdvertisementClick.objects.create(
        advertisement=ad,
        user=request.user if request.user.is_authenticated else None,
        organization=organization,
        target=ad.target,
        display_page=ad.display_page,
        province=province,
        city=city,
        hour=now.hour,
        daypart=ad_daypart_for_hour(now.hour),
        url=target_url,
        ip_address=client_ip(request),
        user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:300],
    )
    return redirect(target_url)


@platform_admin_required
def registrations(request):
    if request.method == "POST":
        profile = get_object_or_404(AccountProfile.objects.select_related("user"), pk=request.POST.get("profile_id"))
        action = request.POST.get("action")
        if action == "approve":
            activate_profile_without_blocking(profile, approved_by=request.user, ip_address=client_ip(request))
            messages.success(
                request,
                f"ثبت‌نام {profile.full_name} تأیید شد؛ فضای کاری در پس‌زمینه آماده می‌شود و پس از تکمیل پیامک موفقیت ارسال خواهد شد.",
            )
        elif action == "reject":
            reject_profile(profile, rejected_by=request.user, note=(request.POST.get("note") or "").strip(), ip_address=client_ip(request))
            messages.warning(request, f"ثبت‌نام {profile.full_name} رد شد.")
        elif action == "suspend":
            profile.status = "suspended"
            profile.verification_note = (request.POST.get("note") or "").strip()
            profile.save(update_fields=["status", "verification_note", "updated_at"])
            messages.warning(request, "حساب تعلیق شد.")
        return redirect("saas:registrations")

    status = (request.GET.get("status") or "pending").strip()
    role = (request.GET.get("role") or "").strip()
    q = (request.GET.get("q") or "").strip()
    qs = AccountProfile.objects.select_related("user", "approved_by").order_by("-created_at")
    if status:
        qs = qs.filter(status=status)
    if role:
        qs = qs.filter(public_role=role)
    if q:
        qs = qs.filter(Q(user__first_name__icontains=q) | Q(user__last_name__icontains=q) | Q(phone__icontains=q) | Q(organization_name__icontains=q))
    return render(request, "saas/registrations.html", {
        "profiles": qs[:300],
        "status": status,
        "role": role,
        "q": q,
        "role_choices": [choice for choice in AccountProfile.ROLE_CHOICES if choice[0] not in {"workshop_staff", "platform_admin", "technician"}],
        "status_choices": AccountProfile.STATUS_CHOICES,
    })


@platform_admin_required
def organizations(request):
    provinces, city_map = province_city_context()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create":
            name = (request.POST.get("name") or "").strip()
            org_type = request.POST.get("organization_type") or Organization.TYPE_WORKSHOP
            owner_phone = normalize_phone(request.POST.get("owner_phone"))
            province, city = canonical_iran_location(
                request.POST.get("province"), request.POST.get("city")
            )
            address = (request.POST.get("address") or "").strip()
            postal_code = only_digits(request.POST.get("postal_code"))
            latitude = (request.POST.get("latitude") or "").strip()
            longitude = (request.POST.get("longitude") or "").strip()
            errors = []
            if len(name) < 2:
                errors.append("نام حساب کسب‌وکار را کامل وارد کنید.")
            if not province or not city:
                errors.append("استان و شهرستان را از فهرست معتبر انتخاب کنید.")
            try:
                latitude_value = Decimal(latitude) if latitude else None
                longitude_value = Decimal(longitude) if longitude else None
            except InvalidOperation:
                latitude_value = longitude_value = None
                errors.append("مختصات انتخاب‌شده معتبر نیست.")
            if errors:
                for error in errors:
                    messages.error(request, error)
            else:
                owner = User.objects.filter(username=owner_phone).first() if owner_phone else None
                org = Organization.objects.create(
                    name=name,
                    slug=unique_org_slug(name),
                    organization_type=org_type,
                    owner=owner,
                    status=request.POST.get("status") or "trial",
                    phone=owner_phone,
                    province=province,
                    city=city,
                    address=address,
                    postal_code=postal_code,
                    latitude=latitude_value,
                    longitude=longitude_value,
                )
                if owner and org_type == Organization.TYPE_WORKSHOP:
                    membership_phone_key = normalize_membership_mobile(owner_phone)
                    OrganizationMembership.objects.update_or_create(organization=org, user=owner, defaults={"role": "owner", "status": "active", "is_primary": True, "created_by": request.user, "phone_key": membership_phone_key, "phone_unique_enforced": bool(membership_phone_key)})
                messages.success(request, "حساب کسب‌وکار ایجاد شد.")
        else:
            org = get_object_or_404(Organization, pk=request.POST.get("organization_id"))
            if action == "update_location":
                province, city = canonical_iran_location(
                    request.POST.get("province"), request.POST.get("city")
                )
                address = (request.POST.get("address") or "").strip()
                postal_code = only_digits(request.POST.get("postal_code"))
                phone = normalize_phone(request.POST.get("phone")) or (request.POST.get("phone") or "").strip()
                email = (request.POST.get("email") or "").strip()
                latitude_raw = (request.POST.get("latitude") or "").strip()
                longitude_raw = (request.POST.get("longitude") or "").strip()
                errors = []
                if not province or not city:
                    errors.append("استان و شهرستان را از فهرست معتبر انتخاب کنید.")
                try:
                    latitude_value = Decimal(latitude_raw) if latitude_raw else None
                    longitude_value = Decimal(longitude_raw) if longitude_raw else None
                except InvalidOperation:
                    latitude_value = longitude_value = None
                    errors.append("مختصات واردشده معتبر نیست.")
                if errors:
                    for error in errors:
                        messages.error(request, error)
                else:
                    org.province = province
                    org.city = city
                    org.address = address or (f"مختصات دقیق: {latitude_value}, {longitude_value}" if latitude_value and longitude_value else "")
                    org.postal_code = postal_code
                    org.phone = phone or org.phone
                    org.email = email
                    org.latitude = latitude_value
                    org.longitude = longitude_value
                    org.save(update_fields=["province", "city", "address", "postal_code", "phone", "email", "latitude", "longitude", "updated_at"])
                    PlatformAuditLog.objects.create(actor=request.user, action="organization_activated", organization=org, description="نشانی و موقعیت حساب کسب‌وکار توسط مدیر سامانه ویرایش شد.", ip_address=client_ip(request))
                    messages.success(request, "نشانی و موقعیت حساب کسب‌وکار ذخیره شد.")
            elif action == "activate":
                org.status = "active"
                audit_action = "organization_activated"
                org.save(update_fields=["status", "updated_at"])
                PlatformAuditLog.objects.create(actor=request.user, action=audit_action, organization=org, description=f"وضعیت حساب کسب‌وکار به {org.get_status_display()} تغییر کرد.", ip_address=client_ip(request))
                messages.success(request, "وضعیت حساب کسب‌وکار تغییر کرد.")
            elif action == "suspend":
                org.status = "suspended"
                audit_action = "organization_suspended"
                org.save(update_fields=["status", "updated_at"])
                PlatformAuditLog.objects.create(actor=request.user, action=audit_action, organization=org, description=f"وضعیت حساب کسب‌وکار به {org.get_status_display()} تغییر کرد.", ip_address=client_ip(request))
                messages.success(request, "وضعیت حساب کسب‌وکار تغییر کرد.")
            elif action == "trial":
                org.status = "trial"
                audit_action = "organization_activated"
                org.save(update_fields=["status", "updated_at"])
                PlatformAuditLog.objects.create(actor=request.user, action=audit_action, organization=org, description=f"وضعیت حساب کسب‌وکار به {org.get_status_display()} تغییر کرد.", ip_address=client_ip(request))
                messages.success(request, "وضعیت حساب کسب‌وکار تغییر کرد.")
            else:
                raise Http404
        return redirect("saas:organizations")

    q = (request.GET.get("q") or "").strip()
    status = (request.GET.get("status") or "").strip()
    qs = Organization.objects.select_related("owner").annotate(member_count=Count("memberships"), subscription_count=Count("subscriptions")).order_by("-created_at")
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(phone__icontains=q) | Q(owner__username__icontains=q))
    if status:
        qs = qs.filter(status=status)
    organization_list = list(qs[:300])
    for item in organization_list:
        item.location_province, item.location_city = canonical_iran_location(
            item.province, item.city
        )
    organization_stats = Organization.objects.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(status="active")),
        trial=Count("id", filter=Q(status="trial")),
        pending=Count("id", filter=Q(status="pending")),
        suspended=Count("id", filter=Q(status="suspended")),
    )
    return render(request, "saas/organizations.html", {
        "organizations": organization_list,
        "q": q,
        "status": status,
        "type_choices": Organization.TYPE_CHOICES,
        "status_choices": Organization.STATUS_CHOICES,
        "provinces": provinces,
        "city_map_json": json.dumps(city_map, ensure_ascii=False),
        "organization_stats": organization_stats,
    })


@platform_admin_required
@require_http_methods(["GET", "POST"])
def database_backup(request):
    if request.method == "POST":
        lock_key = "iranfixit:platform-database-backup:v1"
        try:
            lock_acquired = cache.add(lock_key, str(request.user.pk), 900)
        except Exception:
            lock_acquired = True
        if not lock_acquired:
            messages.warning(request, "یک بکاپ دیگر در حال آماده‌سازی است؛ چند دقیقه بعد دوباره تلاش کنید.")
            return redirect("saas:database_backup")
        try:
            from .database_backup import create_database_backup

            backup_file, extension, content_type = create_database_backup()
        except Exception:
            logger.exception("Platform database backup failed")
            messages.error(request, "ساخت بکاپ کامل نشد. سلامت ابزار pg_dump و دسترسی دیتابیس را بررسی کنید.")
            return redirect("saas:database_backup")
        finally:
            try:
                cache.delete(lock_key)
            except Exception:
                pass
        stamp = timezone.localtime().strftime("%Y%m%d-%H%M%S")
        PlatformAuditLog.objects.create(
            actor=request.user,
            action="platform_settings_updated",
            description=f"بکاپ کامل دیتابیس در {stamp} برای دانلود ایجاد شد.",
            ip_address=client_ip(request),
        )
        response = FileResponse(
            backup_file,
            as_attachment=True,
            filename=f"iranfixit-full-database-{stamp}.{extension}",
            content_type=content_type,
        )
        response["Cache-Control"] = "private, no-store, max-age=0"
        response["Pragma"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response
    return render(request, "saas/database_backup.html", {
        "database_vendor": connection.vendor,
        "tenant_schema_mode": bool(getattr(settings, "ENABLE_DJANGO_TENANTS", False)),
    })


@platform_admin_required
def plans(request):
    ensure_default_plans()
    ensure_default_modules()
    if request.method == "POST":
        action = request.POST.get("action")
        if action in {"save", "save_plan"}:
            plan_id = request.POST.get("plan_id")
            plan = get_object_or_404(SubscriptionPlan, pk=plan_id) if plan_id else SubscriptionPlan()
            plan.name = (request.POST.get("name") or "").strip()
            plan.code = (request.POST.get("code") or "").strip()
            plan.tagline = (request.POST.get("tagline") or "").strip()
            plan.badge_text = (request.POST.get("badge_text") or "").strip()
            try:
                plan.price_toman = parse_toman(request.POST.get("price_toman"))
                plan.discount_percent = min(max(Decimal(normalize_digits(request.POST.get("discount_percent") or "0")), Decimal("0")), Decimal("100"))
            except (InvalidOperation, ValueError):
                plan.price_toman = 0
                plan.discount_percent = 0
            for field in ["trial_days", "duration_months", "max_internal_users", "max_technicians", "max_repairs_per_month", "storage_mb", "sms_quota"]:
                try:
                    setattr(plan, field, max(int(request.POST.get(field) or 0), 0))
                except ValueError:
                    setattr(plan, field, 0)
            plan.period = request.POST.get("period") or "monthly"
            for field in ["allow_parts_market", "allow_auction", "allow_accounting", "allow_api", "allow_custom_domain", "is_active", "is_featured", "is_public"]:
                setattr(plan, field, request.POST.get(field) == "on")
            if not plan.name or not plan.code:
                messages.error(request, "نام و کد پلن الزامی است.")
            elif SubscriptionPlan.objects.exclude(pk=plan.pk).filter(code=plan.code).exists():
                messages.error(request, "کد پلن تکراری است.")
            else:
                with transaction.atomic():
                    plan.save()
                    selected_module_ids = [int(value) for value in request.POST.getlist("modules") if str(value).isdigit()]
                    PlanModule.objects.filter(plan=plan).exclude(module_id__in=selected_module_ids).delete()
                    for index, module_id in enumerate(selected_module_ids):
                        module = ProductModule.objects.filter(pk=module_id, is_active=True).first()
                        if module:
                            PlanModule.objects.update_or_create(
                                plan=plan,
                                module=module,
                                defaults={"included": True, "sort_order": index * 10},
                            )
                messages.success(request, "پلن و امکانات آن ذخیره شد.")
        elif action == "save_module":
            module_id = request.POST.get("module_id")
            module = get_object_or_404(ProductModule, pk=module_id) if module_id else ProductModule()
            module.name = (request.POST.get("module_name") or "").strip()
            module.code = (request.POST.get("module_code") or "").strip()
            module.category = request.POST.get("module_category") or "operations"
            module.description = (request.POST.get("module_description") or "").strip()
            module.icon = (request.POST.get("module_icon") or "box").strip()
            module.is_core = request.POST.get("module_is_core") == "on"
            module.is_active = request.POST.get("module_is_active") == "on"
            try:
                module.monthly_price_toman = parse_toman(request.POST.get("module_price"))
                module.sort_order = max(int(request.POST.get("module_sort_order") or 0), 0)
            except (InvalidOperation, ValueError):
                messages.error(request, "قیمت یا ترتیب ماژول معتبر نیست.")
            else:
                if not module.name or not module.code:
                    messages.error(request, "نام و کد ماژول الزامی است.")
                elif ProductModule.objects.exclude(pk=module.pk).filter(code=module.code).exists():
                    messages.error(request, "کد ماژول تکراری است.")
                else:
                    module.save()
                    messages.success(request, "ماژول فروش ذخیره شد.")
        elif action == "toggle_module":
            module = get_object_or_404(ProductModule, pk=request.POST.get("module_id"))
            module.is_active = not module.is_active
            module.save(update_fields=["is_active", "updated_at"])
            messages.success(request, "وضعیت ماژول تغییر کرد.")
        elif action == "save_discount":
            discount_id = only_digits(request.POST.get("discount_id"))
            discount = get_object_or_404(DiscountCode, pk=discount_id) if discount_id else DiscountCode(created_by=request.user)
            try:
                starts_at = _parse_local_datetime(
                    " ".join(filter(None, [request.POST.get("discount_starts_date"), request.POST.get("discount_starts_time")]))
                    or request.POST.get("discount_starts_at")
                )
                ends_at = _parse_local_datetime(
                    " ".join(filter(None, [request.POST.get("discount_ends_date"), request.POST.get("discount_ends_time")]))
                    or request.POST.get("discount_ends_at")
                )
                value = parse_toman(request.POST.get("discount_value"))
                minimum = parse_toman(request.POST.get("discount_minimum"))
                max_uses = max(int(only_digits(request.POST.get("discount_max_uses")) or 0), 0)
            except (ValidationError, ValueError) as exc:
                messages.error(request, exc.messages[0] if isinstance(exc, ValidationError) else "مقادیر کد تخفیف معتبر نیست.")
            else:
                code = (request.POST.get("discount_code") or "").strip().upper()
                discount_type = request.POST.get("discount_type") or "percent"
                scope = request.POST.get("discount_scope") or "all"
                if not code or not re.fullmatch(r"[A-Z0-9_-]{3,40}", code):
                    messages.error(request, "کد تخفیف باید ۳ تا ۴۰ نویسه انگلیسی، عدد، خط تیره یا زیرخط باشد.")
                elif not starts_at or not ends_at or ends_at <= starts_at:
                    messages.error(request, "زمان پایان کد تخفیف باید بعد از زمان شروع باشد.")
                elif value <= 0 or (discount_type == "percent" and value > 100):
                    messages.error(request, "مقدار تخفیف معتبر نیست.")
                elif DiscountCode.objects.exclude(pk=discount.pk).filter(code__iexact=code).exists():
                    messages.error(request, "این کد تخفیف قبلاً تعریف شده است.")
                else:
                    discount.code = code
                    discount.discount_type = discount_type if discount_type in {"percent", "fixed"} else "percent"
                    discount.value = value
                    discount.scope = scope if scope in {"all", "plan", "module"} else "all"
                    discount.minimum_purchase_toman = minimum
                    discount.starts_at = starts_at
                    discount.ends_at = ends_at
                    discount.max_uses = max_uses
                    discount.is_active = request.POST.get("discount_is_active") == "on"
                    discount.save()
                    messages.success(request, "کد تخفیف زمان‌دار ذخیره شد.")
        elif action == "toggle_discount":
            discount = get_object_or_404(DiscountCode, pk=request.POST.get("discount_id"))
            discount.is_active = not discount.is_active
            discount.save(update_fields=["is_active", "updated_at"])
            messages.success(request, "وضعیت کد تخفیف تغییر کرد.")
        elif action == "save_referral_program":
            setting = ReferralProgramSetting.current()
            try:
                percent = Decimal(normalize_digits(request.POST.get("reward_percent") or "0"))
            except InvalidOperation:
                percent = Decimal("-1")
            signup_reward_raw = normalize_digits(request.POST.get("signup_reward_toman") or "0").strip()
            signup_reward_raw = signup_reward_raw.replace(",", "").replace("٬", "").replace("،", "").replace(" ", "")
            signup_reward_enabled = request.POST.get("signup_reward_enabled") == "on"
            try:
                signup_reward = Decimal(signup_reward_raw)
            except InvalidOperation:
                signup_reward = Decimal("-1")
            if percent < 0 or percent > 100:
                messages.error(request, "درصد پورسانت خرید باید بین صفر تا صد باشد.")
            elif not signup_reward.is_finite() or signup_reward < 0 or signup_reward > Decimal("100000000") or (signup_reward_enabled and signup_reward <= 0):
                messages.error(request, "مبلغ پاداش ثبت‌نام باید معتبر و حداکثر ۱۰۰ میلیون تومان باشد؛ برای فعال‌سازی مبلغی بیشتر از صفر وارد کنید.")
            else:
                setting.reward_percent = percent
                setting.is_active = request.POST.get("referral_is_active") == "on"
                setting.signup_reward_enabled = signup_reward_enabled
                setting.signup_reward_toman = signup_reward
                setting.save()
                messages.success(request, "تنظیمات پورسانت خرید و پاداش ثبت‌نام معرف ذخیره شد.")
        return redirect("saas:plans")
    plans_qs = (
        SubscriptionPlan.objects.filter(is_active=True)
        .annotate(subscription_count=Count("subscriptions"))
        .prefetch_related("module_accesses__module")
        .order_by("sort_order", "price_toman")
    )
    modules_qs = ProductModule.objects.filter(is_active=True).exclude(code="iranfixit-migration").annotate(plan_count=Count("plans", distinct=True)).order_by("category", "sort_order", "name")
    return render(request, "saas/plans.html", {
        "plans": plans_qs,
        "modules": modules_qs,
        "period_choices": SubscriptionPlan.PERIOD_CHOICES,
        "module_categories": ProductModule.CATEGORY_CHOICES,
        "plan_count": plans_qs.count(),
        "public_plan_count": plans_qs.filter(is_public=True, is_active=True).count(),
        "module_count": modules_qs.count(),
        "active_module_count": modules_qs.filter(is_active=True).count(),
        "module_catalog_value": modules_qs.filter(is_active=True).aggregate(total=Sum("monthly_price_toman"))["total"] or 0,
        "discount_codes": DiscountCode.objects.all()[:100],
        "discount_type_choices": DiscountCode.TYPE_CHOICES,
        "discount_scope_choices": DiscountCode.SCOPE_CHOICES,
    })


@platform_admin_required
def subscriptions(request):
    ensure_default_plans()
    public_schema = getattr(settings, "PUBLIC_SCHEMA_NAME", "public")
    current_schema = getattr(connection, "schema_name", public_schema)
    if request.method == "POST" and getattr(settings, "ENABLE_DJANGO_TENANTS", False) and current_schema != public_schema:
        with _public_schema_context():
            return subscriptions(request)
    if request.method == "POST":
        action = request.POST.get("action") or "create"
        if action == "edit_subscription":
            sub = get_object_or_404(Subscription, pk=request.POST.get("subscription_id"))
            end_text = normalize_digits(request.POST.get("ends_at", "")).strip()
            try:
                sub.ends_at = timezone.make_aware(datetime.strptime(end_text, "%Y-%m-%dT%H:%M"))
            except Exception:
                messages.error(request, "تاریخ انقضای پنل معتبر نیست.")
                return redirect("saas:subscriptions")
            sub.status = request.POST.get("status") or sub.status
            sub.save(update_fields=["ends_at","status","updated_at"])
            messages.success(request, "انقضای پنل به‌صورت دستی اصلاح شد.")
            return redirect("saas:subscriptions")
        if action == "edit_module":
            module_sub = get_object_or_404(OrganizationModuleSubscription, pk=request.POST.get("module_subscription_id"))
            end_text = normalize_digits(request.POST.get("ends_at", "")).strip()
            try:
                module_sub.ends_at = timezone.make_aware(datetime.strptime(end_text, "%Y-%m-%dT%H:%M")) if end_text else None
            except Exception:
                messages.error(request, "تاریخ انقضای ماژول معتبر نیست.")
                return redirect("saas:subscriptions")
            module_sub.status = request.POST.get("status") or module_sub.status
            module_sub.save(update_fields=["ends_at","status","updated_at"])
            messages.success(request, "انقضای ماژول اصلاح شد.")
            return redirect("saas:subscriptions")
        organization = get_object_or_404(Organization, pk=request.POST.get("organization_id"))
        plan = get_object_or_404(SubscriptionPlan, pk=request.POST.get("plan_id"))
        days = max(int(request.POST.get("days") or 0), 0)
        status = request.POST.get("status") or "active"
        amount = parse_toman(request.POST.get("amount_toman"), plan.price_toman)
        Subscription.objects.create(
            organization=organization,
            plan=plan,
            status=status,
            starts_at=timezone.now(),
            ends_at=(timezone.now() + timedelta(days=days)) if days else plan_ends_at(plan),
            amount_toman=amount,
            note=(request.POST.get("note") or "").strip(),
        )
        organization.status = "trial" if status == "trial" else "active"
        organization.save(update_fields=["status", "updated_at"])
        messages.success(request, "اشتراک جدید ثبت شد.")
        return redirect("saas:subscriptions")
    qs = Subscription.objects.select_related("organization", "plan").order_by("-created_at")
    return render(request, "saas/subscriptions.html", {
        "subscriptions": qs[:300],
        "organizations": Organization.objects.filter(
            organization_type__in=[
                Organization.TYPE_WORKSHOP,
                Organization.TYPE_SUPPLIER,
                Organization.TYPE_WARRANTY,
                Organization.TYPE_COURIER,
            ]
        ).order_by("organization_type", "name"),
        "plans": SubscriptionPlan.objects.filter(is_active=True).order_by("sort_order", "price_toman"),
        "module_subscriptions": OrganizationModuleSubscription.objects.select_related("organization","module").order_by("organization__name","module__name")[:500],
    })



@platform_admin_required
def tax_management(request):
    setting = PlatformTaxSetting.current()
    if request.method == "POST":
        try:
            percent = Decimal(normalize_digits(request.POST.get("charge_tax_percent", "0")) or "0")
        except Exception:
            percent = Decimal("-1")
        if percent < 0 or percent > 100:
            messages.error(request, "درصد مالیات باید بین صفر تا صد باشد.")
            return redirect("saas:tax_management")
        setting.is_enabled = request.POST.get("is_enabled") == "on"
        setting.charge_tax_percent = percent
        setting.title = (request.POST.get("title") or "مالیات و عوارض خدمات پلتفرم").strip()[:120]
        setting.save()
        messages.success(request, "تنظیمات مالیات شارژ پنل ذخیره شد.")
        return redirect("saas:tax_management")
    rows = SaasPurchaseInvoice.objects.exclude(tax_amount_toman=0).select_related("organization").order_by("-created_at")[:300]
    totals = rows.aggregate(tax=Sum("tax_amount_toman"), subtotal=Sum("subtotal_toman"), total=Sum("amount_toman"))
    return render(request, "saas/tax_management.html", {"setting":setting,"rows":rows,"totals":totals})

def _clean_google_site_verification(value):
    """Accept only Google's verification token, never administrator-supplied HTML."""
    token = (value or "").strip()
    if not token:
        return ""
    if len(token) > 255 or not re.fullmatch(r"[A-Za-z0-9_-]+", token, flags=re.ASCII):
        return None
    return token


@platform_admin_required
def platform_settings(request):
    branding = PlatformBrandingSetting.current()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "save_home_hero":
            hero_id = only_digits(request.POST.get("hero_id"))
            hero = get_object_or_404(PlatformHomeHero, id=hero_id) if hero_id else PlatformHomeHero()
            title = normalize_digits(request.POST.get("hero_title", "")).strip()[:180]
            uploaded = request.FILES.get("hero_image")
            if not title:
                messages.error(request, "عنوان اسلاید هیرو الزامی است.")
                return redirect("saas:platform_settings")
            if not uploaded and not hero.pk and not hero.image and not hero.image_url:
                messages.error(request, "برای اسلاید هیرو یک تصویر انتخاب کنید.")
                return redirect("saas:platform_settings")
            if uploaded:
                error = validate_image_upload(uploaded, max_bytes=5 * 1024 * 1024)
                if error:
                    messages.error(request, error)
                    return redirect("saas:platform_settings")
            def _safe_hero_link(value):
                value = (value or "").strip()[:240]
                if not value:
                    return ""
                if value.startswith("/") and not value.startswith("//"):
                    return value
                if value.lower().startswith(("https://", "http://")):
                    return value
                return ""

            cta_url = _safe_hero_link(request.POST.get("hero_cta_url"))
            secondary_url = _safe_hero_link(request.POST.get("hero_secondary_url"))
            if request.POST.get("hero_cta_url") and not cta_url:
                messages.error(request, "لینک CTA اصلی باید داخلی یا با http/https باشد.")
                return redirect("saas:platform_settings")
            if request.POST.get("hero_secondary_url") and not secondary_url:
                messages.error(request, "لینک CTA دوم باید داخلی یا با http/https باشد.")
                return redirect("saas:platform_settings")

            was_existing = bool(hero.pk)
            hero.title = title
            hero.eyebrow = normalize_digits(request.POST.get("hero_eyebrow", "")).strip()[:100]
            hero.description = normalize_digits(request.POST.get("hero_description", "")).strip()[:420]
            old_hero_image_name = hero.image.name if uploaded and hero.pk and hero.image else ""
            if uploaded:
                hero.image = uploaded
                hero.image_url = ""
            hero.image_alt = normalize_digits(request.POST.get("hero_image_alt", "")).strip()[:180] or title
            hero.cta_label = normalize_digits(request.POST.get("hero_cta_label", "")).strip()[:80]
            hero.cta_url = cta_url
            hero.secondary_label = normalize_digits(request.POST.get("hero_secondary_label", "")).strip()[:80]
            hero.secondary_url = secondary_url
            hero.is_active = request.POST.get("hero_is_active") == "on"
            hero.sort_order = min(int(only_digits(request.POST.get("hero_sort_order")) or 0), 999)
            hero.save()
            if old_hero_image_name and old_hero_image_name != getattr(hero.image, "name", ""):
                try:
                    hero.image.storage.delete(old_hero_image_name)
                except Exception:
                    logger.exception("Could not delete replaced hero image", extra={"hero_id": hero.pk})
            PlatformAuditLog.objects.create(
                actor=request.user, action="platform_settings_updated",
                description=f"اسلاید هیرو «{hero.title}» {'ویرایش' if was_existing else 'اضافه'} شد.",
                ip_address=client_ip(request),
            )
            messages.success(request, "اسلاید صفحه اصلی و تصویر انتخابی ذخیره شد." if was_existing else "اسلاید جدید صفحه اصلی اضافه شد.")
            return redirect("saas:platform_settings")
        if action == "toggle_home_hero":
            hero = get_object_or_404(PlatformHomeHero, id=only_digits(request.POST.get("hero_id")))
            hero.is_active = not hero.is_active
            hero.save(update_fields=["is_active", "updated_at"])
            messages.success(request, "وضعیت نمایش اسلاید بروزرسانی شد.")
            return redirect("saas:platform_settings")
        if action == "delete_home_hero":
            hero = get_object_or_404(PlatformHomeHero, id=only_digits(request.POST.get("hero_id")))
            title = hero.title
            if hero.image:
                hero.image.delete(save=False)
            hero.delete()
            PlatformAuditLog.objects.create(
                actor=request.user, action="platform_settings_updated",
                description=f"اسلاید هیرو «{title}» حذف شد.",
                ip_address=client_ip(request),
            )
            messages.success(request, "اسلاید صفحه اصلی حذف شد.")
            return redirect("saas:platform_settings")
        if action == "save_trust_badge":
            badge_id = only_digits(request.POST.get("badge_id"))
            badge = PlatformTrustBadge.objects.filter(id=badge_id).first() if badge_id else PlatformTrustBadge()
            title = normalize_digits(request.POST.get("badge_title", "")).strip()[:120]
            uploaded = request.FILES.get("badge_image")
            image_url = (request.POST.get("badge_image_url") or "").strip()
            if not title:
                messages.error(request, "عنوان نماد الزامی است.")
                return redirect("saas:platform_settings")
            if uploaded:
                error = validate_image_upload(uploaded, max_bytes=2 * 1024 * 1024)
                if error:
                    messages.error(request, error)
                    return redirect("saas:platform_settings")
                if badge.pk and badge.image:
                    badge.image.delete(save=False)
                badge.image = uploaded
            if not uploaded and not badge.image and not image_url:
                messages.error(request, "برای نماد یک تصویر بارگذاری کنید یا نشانی تصویر را وارد کنید.")
                return redirect("saas:platform_settings")
            badge.badge_type = request.POST.get("badge_type") if request.POST.get("badge_type") in dict(PlatformTrustBadge.BADGE_TYPES) else "custom"
            badge.title = title
            badge.image_url = image_url
            badge.target_url = (request.POST.get("badge_target_url") or "").strip()
            badge.is_active = request.POST.get("badge_is_active") == "on"
            badge.sort_order = min(int(only_digits(request.POST.get("badge_sort_order")) or 0), 999)
            badge.save()
            messages.success(request, "نماد اعتماد صفحه اصلی ذخیره شد.")
            return redirect("saas:platform_settings")
        if action == "delete_trust_badge":
            badge = get_object_or_404(PlatformTrustBadge, id=only_digits(request.POST.get("badge_id")))
            if badge.image:
                badge.image.delete(save=False)
            badge.delete()
            messages.success(request, "نماد اعتماد حذف شد.")
            return redirect("saas:platform_settings")
        if action == "clear_logo":
            if branding.logo:
                branding.logo.delete(save=False)
                branding.logo = ""
                branding.save(update_fields=["logo", "updated_at"])
            messages.success(request, "لوگوی سامانه حذف شد.")
            return redirect("saas:platform_settings")
        if action == "clear_favicon":
            if branding.favicon:
                branding.favicon.delete(save=False)
                branding.favicon = ""
                branding.save(update_fields=["favicon", "updated_at"])
            messages.success(request, "فاوآیکون فعلی حذف شد.")
            return redirect("saas:platform_settings")
        if action in {"clear_default_workshop_logo", "clear_default_workshop_cover"}:
            field_name = action.removeprefix("clear_")
            image = getattr(branding, field_name)
            if image:
                image.delete(save=False)
                setattr(branding, field_name, "")
                branding.save(update_fields=[field_name, "updated_at"])
            messages.success(request, "تصویر پیش‌فرض تعمیرگاه حذف شد و تصویر داخلی سامانه جایگزین شد.")
            return redirect("saas:platform_settings")
        if action == "save_branding":
            google_site_verification = _clean_google_site_verification(
                request.POST.get("google_site_verification", "")
            )
            if google_site_verification is None:
                messages.error(request, "فقط مقدار کد تأیید Google Search Console را وارد کنید؛ تگ HTML یا نویسهٔ نامعتبر پذیرفته نمی‌شود.")
                return redirect("saas:platform_settings")
            logo_uploaded = request.FILES.get("logo")
            if logo_uploaded:
                error = validate_image_upload(logo_uploaded, max_bytes=5 * 1024 * 1024)
                if error:
                    messages.error(request, error)
                    return redirect("saas:platform_settings")
                if branding.logo:
                    branding.logo.delete(save=False)
                branding.logo = logo_uploaded
            uploaded = request.FILES.get("favicon")
            if uploaded:
                error = validate_image_upload(uploaded, max_bytes=1024 * 1024)
                if error:
                    messages.error(request, error.replace("۵ مگابایت", "۱ مگابایت"))
                    return redirect("saas:platform_settings")
                if branding.favicon:
                    branding.favicon.delete(save=False)
                branding.favicon = uploaded
            for field_name in ("default_workshop_logo", "default_workshop_cover"):
                workshop_image = request.FILES.get(field_name)
                if not workshop_image:
                    continue
                error = validate_image_upload(workshop_image, max_bytes=5 * 1024 * 1024)
                if error:
                    messages.error(request, error)
                    return redirect("saas:platform_settings")
                current_image = getattr(branding, field_name)
                if current_image:
                    current_image.delete(save=False)
                setattr(branding, field_name, workshop_image)
            branding.site_name = normalize_digits(request.POST.get("site_name", "")).strip() or "سامانه مدیریت ایران فیکسیت"
            branding.home_title = normalize_digits(request.POST.get("home_title", "")).strip() or branding.site_name
            branding.meta_description = normalize_digits(request.POST.get("meta_description", "")).strip()
            branding.meta_keywords = normalize_digits(request.POST.get("meta_keywords", "")).strip()
            branding.google_site_verification = google_site_verification
            branding.contact_address = normalize_digits(request.POST.get("contact_address", "")).strip()
            branding.contact_phone = normalize_phone(request.POST.get("contact_phone")) or normalize_digits(request.POST.get("contact_phone", "")).strip()
            branding.instagram_url = (request.POST.get("instagram_url") or "").strip()
            branding.telegram_url = (request.POST.get("telegram_url") or "").strip()
            branding.whatsapp_url = (request.POST.get("whatsapp_url") or "").strip()
            branding.save()
            PlatformAuditLog.objects.create(
                actor=request.user, action="platform_settings_updated",
                description="هویت سایت، تصاویر پیش‌فرض تعمیرگاه، سئوی صفحه اصلی و کد تأیید سرچ کنسول بروزرسانی شد.",
                ip_address=client_ip(request),
            )
            messages.success(request, "هویت سایت و تنظیمات سئو ذخیره شد.")
            return redirect("saas:platform_settings")
    hero_edit_id = only_digits(request.GET.get("hero_edit"))
    hero_edit = PlatformHomeHero.objects.filter(id=hero_edit_id).first() if hero_edit_id else None
    return render(request, "saas/platform_branding_settings.html", {
        "branding": branding,
        "hero_slides": PlatformHomeHero.objects.all(),
        "hero_edit": hero_edit,
        "trust_badges": PlatformTrustBadge.objects.all(),
        "trust_badge_types": PlatformTrustBadge.BADGE_TYPES,
    })


@platform_admin_required
def platform_site_status_settings(request):
    with public_schema_context():
        setting = PlatformSiteStatusSetting.current()
    if request.method == "POST":
        mode = (request.POST.get("mode") or "").strip()
        valid_modes = {value for value, _label in PlatformSiteStatusSetting.MODE_CHOICES}
        title = (request.POST.get("title") or "").strip()[:180]
        message_text = (request.POST.get("message") or "").strip()[:2000]
        action_label = (request.POST.get("action_label") or "").strip()[:80]
        action_url = (request.POST.get("action_url") or "").strip()[:500]

        if mode not in valid_modes:
            messages.error(request, "حالت انتخاب‌شده معتبر نیست.")
            return redirect("saas:platform_site_status_settings")
        if mode != PlatformSiteStatusSetting.MODE_NORMAL and (not title or not message_text):
            messages.error(request, "برای پیام مهم یا حالت در دست ساخت، عنوان و متن پیام الزامی است.")
            return redirect("saas:platform_site_status_settings")
        if action_url and not (action_url.startswith("/") or urlparse(action_url).scheme in {"http", "https"}):
            messages.error(request, "لینک اقدام باید با / شروع شود یا یک نشانی کامل http/https باشد.")
            return redirect("saas:platform_site_status_settings")

        previous_mode = setting.mode
        with public_schema_context():
            setting.mode = mode
            setting.title = title or "در حال بهبود ایران فیکسیت هستیم"
            setting.message = message_text or "سامانه در حال ارائه خدمت است."
            setting.action_label = action_label
            setting.action_url = action_url
            setting.updated_by = request.user
            setting.save()
            PlatformAuditLog.objects.create(
                actor=request.user,
                action="platform_settings_updated",
                description=f"وضعیت دسترسی سایت از {previous_mode} به {mode} تغییر کرد.",
                ip_address=client_ip(request),
            )
        cache.delete("iranfixit:platform-site-status:v1")
        messages.success(request, "وضعیت سایت بلافاصله به‌روزرسانی شد.")
        return redirect("saas:platform_site_status_settings")

    return render(
        request,
        "saas/platform_site_status_settings.html",
        {"setting": setting, "mode_choices": PlatformSiteStatusSetting.MODE_CHOICES},
    )


def _platform_news_datetime(value, fallback=None):
    """Parse the Jalali date and local time used by the news editor."""
    value = normalize_digits(value or "").strip().replace("-", "/")
    if not value:
        return fallback
    try:
        date_part, _, time_part = value.partition(" ")
        return parse_jalali_datetime(date_part, time_part or "00:00")
    except ValidationError:
        return fallback


@platform_admin_required
def platform_news(request):
    feature_setting = PlatformFeatureSetting.current()
    ai_setting = PlatformAISetting.current()
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "save_features":
            feature_setting.part_chat_enabled = request.POST.get("part_chat_enabled") == "on"
            feature_setting.save(update_fields=["part_chat_enabled", "updated_at"])
            cache.delete("platform-part-chat-enabled-v1")
            PlatformAuditLog.objects.create(
                actor=request.user,
                action="platform_features_updated",
                description="Platform part-market chat setting updated.",
                ip_address=client_ip(request),
            )
            messages.success(request, "Part-market chat setting saved.")
            return redirect("saas:platform_news")
        if action == "save_news":
            news_id = only_digits(request.POST.get("news_id"))
            item = PlatformNewsItem.objects.filter(pk=news_id).first() if news_id else PlatformNewsItem(created_by=request.user)
            if not item:
                messages.error(request, "خبر انتخاب‌شده پیدا نشد.")
                return redirect("saas:platform_news")
            title = normalize_digits(request.POST.get("title", "")).strip()[:180]
            summary = normalize_digits(request.POST.get("summary", "")).strip()[:900]
            if not title or not summary:
                messages.error(request, "عنوان و خلاصه خبر الزامی است.")
                return redirect("saas:platform_news")
            item.title = title
            item.summary = summary
            item.source_name = normalize_digits(request.POST.get("source_name", "")).strip()[:120]
            item.source_url = (request.POST.get("source_url") or "").strip()
            item.is_active = request.POST.get("is_active") == "on"
            item.is_pinned = request.POST.get("is_pinned") == "on"
            item.published_at = _platform_news_datetime(
                " ".join(filter(None, [request.POST.get("published_at_jalali"), request.POST.get("published_at_time")])),
                item.published_at or timezone.now(),
            )
            item.expires_at = _platform_news_datetime(
                " ".join(filter(None, [request.POST.get("expires_at_jalali"), request.POST.get("expires_at_time")]))
            )
            item.save()
            PlatformAuditLog.objects.create(
                actor=request.user,
                action="platform_news_updated",
                description=f"خبر «{item.title}» ذخیره شد.",
                ip_address=client_ip(request),
            )
            messages.success(request, "خبر ذخیره شد و مطابق وضعیت انتشار در داشبورد نمایش داده می‌شود.")
            return redirect("saas:platform_news")
        if action == "toggle_news":
            item = get_object_or_404(PlatformNewsItem, pk=only_digits(request.POST.get("news_id")))
            item.is_active = not item.is_active
            item.save(update_fields=["is_active", "updated_at"])
            messages.success(request, "وضعیت انتشار خبر تغییر کرد.")
            return redirect("saas:platform_news")
        if action == "delete_news":
            item = get_object_or_404(PlatformNewsItem, pk=only_digits(request.POST.get("news_id")))
            title = item.title
            item.delete()
            PlatformAuditLog.objects.create(
                actor=request.user,
                action="platform_news_updated",
                description=f"خبر «{title}» حذف شد.",
                ip_address=client_ip(request),
            )
            messages.success(request, "خبر حذف شد.")
            return redirect("saas:platform_news")
        if action == "discover_news":
            topic = normalize_digits(request.POST.get("topic", "")).strip()
            count = max(1, min(int(only_digits(request.POST.get("count")) or 3), 5))
            if not topic:
                messages.error(request, "موضوع جست‌وجوی خبر را وارد کنید.")
                return redirect("saas:platform_news")
            try:
                from .news_service import discover_news_with_ai

                rows = discover_news_with_ai(ai_setting, topic, count=count)
                with transaction.atomic():
                    for row in rows:
                        PlatformNewsItem.objects.create(
                            title=row["title"],
                            summary=row["summary"],
                            source_type="ai",
                            source_name=row.get("source_name", ""),
                            source_url=row.get("source_url", ""),
                            ai_prompt=topic,
                            is_active=False,
                            created_by=request.user,
                        )
                messages.success(request, f"{len(rows)} خبر منبع‌دار به‌صورت پیش‌نویس ساخته شد؛ پس از بازبینی آن‌ها را منتشر کنید.")
            except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
                logger.warning("AI news discovery failed: %s", exc)
                messages.error(request, f"جست‌وجوی هوشمند خبر انجام نشد: {exc}")
            return redirect("saas:platform_news")
    news_items = PlatformNewsItem.objects.select_related("created_by").order_by("-is_pinned", "-published_at", "-id")[:100]
    return render(request, "saas/platform_news.html", {
        "feature_setting": feature_setting,
        "ai_setting": ai_setting,
        "news_items": news_items,
        "today_jalali": format_jalali_date(timezone.localdate()),
    })


@platform_admin_required
@require_http_methods(["GET", "POST"])
def platform_announcements(request):
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "save":
            announcement_id = only_digits(request.POST.get("announcement_id"))
            item = get_object_or_404(PlatformAnnouncement, pk=announcement_id) if announcement_id else PlatformAnnouncement(created_by=request.user)
            item.title = (request.POST.get("title") or "").strip()[:180]
            item.body = (request.POST.get("body") or "").strip()[:3000]
            audience = request.POST.get("audience") or "all"
            item.audience = audience if audience in dict(PlatformAnnouncement.AUDIENCE_CHOICES) else "all"
            organization_id = only_digits(request.POST.get("organization"))
            item.organization = Organization.objects.filter(pk=organization_id).first() if organization_id else None
            try:
                starts_jalali = (request.POST.get("starts_at_jalali") or "").strip()
                ends_jalali = (request.POST.get("ends_at_jalali") or "").strip()
                item.starts_at = (
                    parse_jalali_datetime(starts_jalali, request.POST.get("starts_at_time") or "00:00")
                    if starts_jalali else _platform_news_datetime(request.POST.get("starts_at"), timezone.now())
                )
                item.ends_at = (
                    parse_jalali_datetime(ends_jalali, request.POST.get("ends_at_time") or "23:59")
                    if ends_jalali else _platform_news_datetime(request.POST.get("ends_at"))
                )
            except ValidationError as exc:
                messages.error(request, exc.messages[0] if exc.messages else "تاریخ یا ساعت معتبر نیست.")
                return redirect("saas:platform_announcements")
            item.is_active = request.POST.get("is_active") == "on"
            item.priority = min(int(only_digits(request.POST.get("priority")) or 0), 100)
            item.action_label = (request.POST.get("action_label") or "").strip()[:80]
            item.action_url = (request.POST.get("action_url") or "").strip()[:500]
            uploaded_image = request.FILES.get("image")
            image_error = validate_image_upload(uploaded_image, max_bytes=3 * 1024 * 1024) if uploaded_image else ""
            if request.POST.get("remove_image") == "on":
                item.image = None
            if uploaded_image and not image_error:
                item.image = uploaded_image
            if not item.title or not item.body:
                messages.error(request, "عنوان و متن اطلاع‌رسانی الزامی است.")
            elif image_error:
                messages.error(request, image_error)
            elif item.ends_at and item.ends_at <= item.starts_at:
                messages.error(request, "زمان پایان باید بعد از زمان شروع باشد.")
            elif item.action_url and not item.action_url.startswith(("/", "https://", "http://")):
                messages.error(request, "لینک اقدام باید داخلی یا با http/https آغاز شود.")
            else:
                item.save()
                messages.success(request, "اطلاع‌رسانی ذخیره شد.")
            return redirect("saas:platform_announcements")
        if action == "delete":
            get_object_or_404(PlatformAnnouncement, pk=only_digits(request.POST.get("announcement_id"))).delete()
            messages.success(request, "اطلاع‌رسانی حذف شد.")
            return redirect("saas:platform_announcements")
    try:
        import jdatetime
        today_jalali = jdatetime.date.fromgregorian(date=timezone.localdate()).strftime("%Y/%m/%d")
    except ImportError:
        today_jalali = ""
    return render(request, "saas/platform_announcements.html", {
        "announcements": PlatformAnnouncement.objects.select_related("organization").all()[:100],
        "organizations": Organization.objects.filter(status="active").order_by("name")[:500],
        "audience_choices": PlatformAnnouncement.AUDIENCE_CHOICES,
        "today_jalali": today_jalali,
    })


@login_required
@require_POST
def dismiss_platform_announcement(request, announcement_id):
    with public_schema_context():
        item = get_object_or_404(PlatformAnnouncement, pk=announcement_id)
        PlatformAnnouncementDismissal.objects.get_or_create(announcement=item, user_id=request.user.pk)
    dismissed = {str(value) for value in request.session.get("dismissed_platform_announcements", [])}
    dismissed.add(str(announcement_id))
    request.session["dismissed_platform_announcements"] = sorted(dismissed)
    request.session.modified = True
    if request.POST.get("continue_to_action") == "1" and item.action_url:
        target = item.action_url.strip()
        parsed_target = urlparse(target)
        # The destination is read from the saved announcement, never from a
        # client-supplied URL. Accept only normal local paths or HTTP(S) links.
        if target.startswith("/") and not target.startswith("//") and "\\" not in target:
            return redirect(target)
        if parsed_target.scheme in {"http", "https"} and parsed_target.netloc:
            return redirect(target)
    referrer = request.META.get("HTTP_REFERER", "")
    parsed = urlparse(referrer)
    if referrer and (not parsed.netloc or parsed.netloc == request.get_host()):
        return redirect(parsed.path or "/")
    return redirect("/")


@platform_admin_required
def platform_payment_settings(request):
    """Global platform settings that should not live inside a tenant/workshop panel."""
    gateways = PaymentGatewaySetting.ensure_all()
    card_transfer = PlatformCardTransferSetting.current()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "save_gateways":
            card_transfer.is_active = request.POST.get("card_transfer_is_active") == "on"
            card_transfer.card_number = card_digits(request.POST.get("card_transfer_card_number", ""))
            card_transfer.account_holder = (request.POST.get("card_transfer_account_holder") or "").strip()[:160]
            card_transfer.bank_name = (request.POST.get("card_transfer_bank_name") or "").strip()[:80]
            if card_transfer.is_active and not card_transfer.is_configured:
                messages.error(request, "برای فعال‌سازی کارت به کارت SaaS، شماره کارت ۱۶ رقمی و نام دارنده را وارد کنید.")
                return redirect("saas:platform_payment_settings")
            default_gateway = (request.POST.get("default_gateway") or "").strip()
            selected_active_gateways = []
            for gateway in gateways:
                prefix = f"gateway_{gateway.gateway}_"
                if request.POST.get(prefix + "is_active") == "on":
                    selected_active_gateways.append(gateway.gateway)
            if len(selected_active_gateways) == 1 and not default_gateway:
                default_gateway = selected_active_gateways[0]
            if selected_active_gateways and default_gateway not in selected_active_gateways:
                messages.error(request, "درگاه پیش‌فرض باید یکی از درگاه‌های فعال باشد.")
                return redirect("saas:platform_payment_settings")
            for gateway in gateways:
                prefix = f"gateway_{gateway.gateway}_"
                gateway.is_active = gateway.gateway in selected_active_gateways
                gateway.sandbox = request.POST.get(prefix + "sandbox") == "on"
                gateway.merchant_id = normalize_digits(request.POST.get(prefix + "merchant_id", "")).strip()
                gateway.description = (request.POST.get(prefix + "description") or "").strip()[:260]
                if gateway.gateway == "zarinpal":
                    # زرین‌پال در این محصول فقط Merchant ID می‌خواهد؛ endpointها ثابت و امن هستند.
                    gateway.terminal_id = ""
                    gateway.username = ""
                    gateway.set_password("")
                    gateway.set_api_key("")
                    gateway.timeout_seconds = 20
                    gateway.apply_default_endpoints(force=True)
                else:
                    gateway.terminal_id = normalize_digits(request.POST.get(prefix + "terminal_id", "")).strip()
                    gateway.username = normalize_digits(request.POST.get(prefix + "username", "")).strip()
                    gateway.request_url = (request.POST.get(prefix + "request_url") or "").strip()
                    gateway.payment_url = (request.POST.get(prefix + "payment_url") or "").strip()
                    gateway.verify_url = (request.POST.get(prefix + "verify_url") or "").strip()
                    try:
                        gateway.timeout_seconds = min(max(int(only_digits(request.POST.get(prefix + "timeout_seconds", "20")) or 20), 5), 60)
                    except ValueError:
                        gateway.timeout_seconds = 20
                    password = request.POST.get(prefix + "password", "")
                    api_key = request.POST.get(prefix + "api_key", "")
                    if request.POST.get(prefix + "clear_password") == "on":
                        gateway.set_password("")
                    elif password:
                        gateway.set_password(password)
                    if request.POST.get(prefix + "clear_api_key") == "on":
                        gateway.set_api_key("")
                    elif api_key:
                        gateway.set_api_key(api_key)
                gateway.is_default = bool(gateway.is_active and gateway.gateway == default_gateway and gateway.is_configured)
                gateway.save()
            card_transfer.save()
            PlatformAuditLog.objects.create(actor=request.user, action="platform_settings_updated", description="تنظیمات درگاه‌های پرداخت و کارت به کارت SaaS ذخیره شد.", metadata={"card_transfer_active": card_transfer.is_configured}, ip_address=client_ip(request))
            messages.success(request, "تنظیمات سراسری درگاه‌های پرداخت ذخیره شد.")
            return redirect("saas:platform_payment_settings")
    return render(request, "saas/platform_payment_settings.html", {
        "gateway_rows": [{"setting": gateway, "meta": GATEWAY_META[gateway.gateway], "stored_password": gateway.get_password(), "stored_api_key": gateway.get_api_key()} for gateway in gateways],
        "card_transfer": card_transfer,
        "callback_example": _public_absolute_url("/payment/callback/<transaction-id>/", request),
    })


@platform_admin_required
def theft_report_settings(request):
    theft_setting = TheftReportSetting.current()
    feature_setting = PlatformFeatureSetting.current()
    if request.method == "POST":
        if request.POST.get("action") == "save_part_market_fee":
            fee_raw = normalize_digits(request.POST.get("part_market_fee_toman") or "").strip()
            fee_raw = fee_raw.replace(",", "").replace("٬", "").replace("،", "").replace(" ", "")
            fee_enabled = request.POST.get("part_market_fee_enabled") == "on"
            if not fee_raw.isdecimal():
                messages.error(request, "مبلغ کارمزد را به‌صورت عدد معتبر وارد کنید.")
            else:
                fee_amount = Decimal(fee_raw)
                if fee_enabled and fee_amount <= 0:
                    messages.error(request, "برای فعال‌سازی پذیرش پیشنهاد، کارمزد ثابت باید بیشتر از صفر باشد.")
                else:
                    feature_setting.part_market_fee_enabled = fee_enabled
                    feature_setting.part_market_fee_toman = fee_amount
                    feature_setting.save(update_fields=["part_market_fee_enabled", "part_market_fee_toman", "updated_at"])
                    PlatformAuditLog.objects.create(
                        actor=request.user,
                        action="platform_part_market_fee_updated",
                        description="کارمزد سامانه برای اتصال در بازار قطعه به‌روزرسانی شد.",
                        ip_address=client_ip(request),
                        metadata={"enabled": fee_enabled, "amount_toman": str(fee_amount)},
                    )
                    messages.success(request, "تنظیم کارمزد سامانه برای اتصال در بازار قطعه ذخیره شد.")
            return redirect("saas:theft_report_settings")
        theft_setting.is_enabled = request.POST.get("theft_is_enabled") == "on"
        theft_setting.payment_required = request.POST.get("theft_payment_required") == "on"
        theft_setting.service_title = normalize_digits(request.POST.get("theft_service_title", "")).strip()[:160] or "ثبت گزارش سرقت IMEI"
        theft_setting.price_toman = positive_money(request.POST.get("theft_price_toman"))
        theft_setting.approval_mode = request.POST.get("theft_approval_mode") if request.POST.get("theft_approval_mode") in {"automatic", "manual"} else "manual"
        theft_setting.public_cta_enabled = request.POST.get("theft_public_cta_enabled") == "on"
        theft_setting.base_validity_days = min(max(int(only_digits(request.POST.get("theft_base_validity_days", "30")) or 30), 1), 365)
        theft_setting.renewal_months = min(max(int(only_digits(request.POST.get("theft_renewal_months", "6")) or 6), 1), 24)
        theft_setting.renewal_price_toman = positive_money(request.POST.get("theft_renewal_price_toman"))
        theft_setting.renewal_reminder_days_before = min(max(int(only_digits(request.POST.get("theft_renewal_reminder_days", "7")) or 7), 1), 60)
        theft_setting.renewal_sms_enabled = request.POST.get("theft_renewal_sms_enabled") == "on"
        theft_setting.terms_version = normalize_digits(request.POST.get("theft_terms_version", "1.0")).strip()[:30] or "1.0"
        theft_setting.terms_text = (request.POST.get("theft_terms_text") or "").strip()
        if theft_setting.payment_required and theft_setting.price_toman <= 0:
            messages.error(request, "برای فعال‌بودن پرداخت گزارش سرقت، تعرفه باید بیشتر از صفر باشد.")
        elif theft_setting.renewal_price_toman <= 0 or not theft_setting.terms_text:
            messages.error(request, "تعرفه تمدید و متن قوانین باید کامل باشند.")
        else:
            theft_setting.save()
            PlatformAuditLog.objects.create(
                actor=request.user, action="theft_report_settings_updated",
                description="تنظیمات و تعرفه ثبت گزارش سرقت بروزرسانی شد.", ip_address=client_ip(request),
                metadata={"payment_required": theft_setting.payment_required, "price_toman": str(theft_setting.price_toman), "approval_mode": theft_setting.approval_mode},
            )
            messages.success(request, "تعرفه، اعتبار و قوانین گزارش سرقت ذخیره شد.")
        return redirect("saas:theft_report_settings")
    return render(request, "saas/theft_report_settings.html", {"theft_setting": theft_setting, "feature_setting": feature_setting})


def _clean_sms_provider_error(value: str) -> str:
    """Render old provider failures as readable Persian instead of escaped JSON."""
    raw = str(value or "").strip()
    if not raw:
        return ""

    candidates = [raw]
    if ":" in raw and "{" in raw:
        candidates.append(raw[raw.find("{"):])

    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        meta = payload.get("meta") or {}
        message = meta.get("message") or payload.get("message") or payload.get("error")
        code = meta.get("message_code") or payload.get("code") or payload.get("_http_status")
        if message:
            return f"{message} (کد {code})" if code else str(message)

    # Older records may contain a JSON string with literal unicode escapes.
    try:
        decoded = raw.encode("utf-8").decode("unicode_escape") if "\\u" in raw else raw
    except UnicodeError:
        decoded = raw
    return decoded[:800]


@platform_admin_required
def part_market_fee_reports(request):
    """Read-only platform-wide audit trail for one-time marketplace credits."""
    search = normalize_digits(request.GET.get("q", "")).strip()[:120]
    organization_id = int(only_digits(request.GET.get("organization", "")) or 0)
    start_raw = (request.GET.get("from") or "").strip()
    end_raw = (request.GET.get("to") or "").strip()
    start_date = end_date = None
    try:
        start_date = date.fromisoformat(start_raw) if start_raw else None
    except ValueError:
        start_raw = ""
    try:
        end_date = date.fromisoformat(end_raw) if end_raw else None
    except ValueError:
        end_raw = ""

    page_number = max(int(only_digits(request.GET.get("page")) or 1), 1)
    page_size = 30
    with public_schema_context():
        queryset = PartMarketFeeDebit.objects.select_related("organization", "charged_by").order_by("-created_at", "-id")
        if organization_id:
            queryset = queryset.filter(organization_id=organization_id)
        if start_date:
            queryset = queryset.filter(created_at__date__gte=start_date)
        if end_date:
            queryset = queryset.filter(created_at__date__lte=end_date)
        if search:
            queryset = queryset.filter(
                Q(organization__name__icontains=search)
                | Q(source_schema_name__icontains=search)
                | Q(idempotency_key__icontains=search)
                | Q(charged_by__username__icontains=search)
            )
        total_rows = queryset.count()
        summary = queryset.aggregate(total=Sum("amount_toman"), count=Count("pk"))
        page_count = max((total_rows + page_size - 1) // page_size, 1)
        page_number = min(page_number, page_count)
        rows = list(queryset[(page_number - 1) * page_size:page_number * page_size])
        organizations = list(
            Organization.objects.filter(part_market_fee_debits__isnull=False)
            .distinct().order_by("name").values("id", "name")
        )
    pagination_query = request.GET.copy()
    pagination_query.pop("page", None)
    return render(request, "saas/part_market_fee_reports.html", {
        "rows": rows,
        "summary": {"count": summary.get("count") or 0, "total": summary.get("total") or 0},
        "organizations": organizations,
        "filters": {"q": search, "organization": organization_id, "from": start_raw, "to": end_raw},
        "page_number": page_number,
        "page_count": page_count,
        "pagination_query": pagination_query.urlencode(),
    })


@platform_admin_required
def platform_sms_reports(request):
    status_filter = (request.GET.get("status") or "").strip()
    organization_filter = only_digits(request.GET.get("organization"))
    template_filter = normalize_digits(request.GET.get("template", "")).strip()
    search = normalize_digits(request.GET.get("q", "")).strip()
    summary = {"total": 0, "sent": 0, "failed": 0, "queued": 0, "tenant_errors": 0, "success_rate": 0, "provider_cost_total": 0, "wallet_charged_total": 0, "wallet_refunded_total": 0, "wallet_net_total": 0}
    organizations = Organization.objects.filter(status__in=["trial", "active", "suspended"]).only(
        "id", "name", "schema_name", "owner_id", "sms_credit_balance_toman"
    ).order_by("name")
    organization_choices = list(organizations)
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        selected = request.POST.getlist("selected")[:200]
        grouped_ids = {}
        for value in selected:
            match = re.fullmatch(r"(\d+):(\d+)", str(value or ""))
            if match:
                grouped_ids.setdefault(int(match.group(1)), set()).add(int(match.group(2)))
        if action != "bulk_delete" or not grouped_ids:
            messages.error(request, "حداقل یک گزارش پیامک را علامت بزنید.")
        else:
            organizations_by_id = {item.id: item for item in organization_choices}
            deleted_count = 0
            failed_workspaces = 0
            for organization_id, notification_ids in grouped_ids.items():
                organization = organizations_by_id.get(organization_id)
                if not organization:
                    continue
                try:
                    with _schema_context_for(operational_schema_for_organization(organization)):
                        deleted, _detail = RepairNotification.all_objects.filter(
                            organization_id=organization_id,
                            channel="sms",
                            id__in=notification_ids,
                        ).delete()
                        deleted_count += deleted
                except Exception:
                    failed_workspaces += 1
                    logger.exception("Could not bulk-delete SMS reports for organization %s", organization_id)
            if deleted_count:
                try:
                    cache.set(
                        "platform-sms-report-revision-v1",
                        timezone.now().isoformat(),
                        None,
                    )
                except Exception:
                    pass
                PlatformAuditLog.objects.create(
                    actor=request.user,
                    action="platform_settings_updated",
                    description=f"{deleted_count} گزارش ارسال پیامک به‌صورت گروهی حذف شد.",
                    ip_address=client_ip(request),
                )
                messages.success(request, f"{deleted_count} گزارش پیامک حذف شد.")
            if failed_workspaces:
                messages.warning(request, f"حذف گزارش در {failed_workspaces} فضای کاری کامل نشد؛ گزارش خطا ثبت شد.")
        redirect_url = reverse("saas:platform_sms_reports")
        if request.GET.urlencode():
            redirect_url = f"{redirect_url}?{request.GET.urlencode()}"
        return redirect(redirect_url)
    if organization_filter:
        organizations = organizations.filter(id=organization_filter)
    organizations = list(organizations)
    page_number = max(int(only_digits(request.GET.get("page")) or 1), 1)
    from .cross_tenant_metrics import platform_sms_page_rows, platform_sms_summary_rows

    try:
        report_revision = cache.get("platform-sms-report-revision-v1") or "initial"
    except Exception:
        report_revision = "initial"
    cache_identity = hashlib.sha256(
        f"{report_revision}|{organization_filter}|{status_filter}|{template_filter}|{search}".encode("utf-8")
    ).hexdigest()[:20]
    summary_cache_key = f"platform-sms-report-summary-v5:{cache_identity}"
    try:
        summary_rows = cache.get(summary_cache_key)
    except Exception:
        summary_rows = None
    if summary_rows is None:
        summary_rows, _missing_count = platform_sms_summary_rows(
            organizations,
            status_filter=status_filter,
            template_filter=template_filter,
            search=search,
        )
        try:
            # These lifetime aggregates scan tenant schemas. Keep them warm
            # longer; the live page rows below use a separate short cache.
            cache.set(summary_cache_key, summary_rows, 600)
        except Exception:
            pass
    filtered_count = 0
    for item in summary_rows:
        summary["total"] += int(item.get("total") or 0)
        summary["sent"] += int(item.get("sent") or 0)
        summary["failed"] += int(item.get("failed") or 0)
        summary["queued"] += int(item.get("queued") or 0)
        summary["provider_cost_total"] += item.get("provider_cost_total") or 0
        summary["wallet_charged_total"] += item.get("wallet_charged_total") or 0
        summary["wallet_refunded_total"] += item.get("wallet_refunded_total") or 0
        filtered_count += int(item.get("filtered_count") or 0)
    summary["wallet_net_total"] = summary["wallet_charged_total"] - summary["wallet_refunded_total"]
    # Legacy workspaces without the notifications table simply have no SMS
    # history. They are not provider/schema failures and must not inflate the
    # operational error KPI.
    summary["tenant_errors"] = 0
    page_obj = Paginator(range(filtered_count), 30).get_page(page_number)
    page_cache_key = f"platform-sms-report-page-v5:{cache_identity}:{page_obj.number}"
    try:
        raw_rows = cache.get(page_cache_key)
    except Exception:
        raw_rows = None
    if raw_rows is None:
        raw_rows, _row_missing_count = platform_sms_page_rows(
            organizations,
            page=page_obj.number,
            page_size=30,
            status_filter=status_filter,
            template_filter=template_filter,
            search=search,
        )
        try:
            # Keep operational rows fresh while allowing brief repeated-page
            # caching. Summary aggregates remain cached separately for 5 min.
            cache.set(page_cache_key, raw_rows, 20)
        except Exception:
            pass
    organization_by_id = {int(item.id): item for item in organizations}
    try:
        sms_unit_price = Decimal(SmsProviderSetting.current().sms_unit_price_toman or 0)
    except Exception:
        sms_unit_price = Decimal("0")
    status_labels = dict(RepairNotification.DELIVERY_STATUS)
    # In this workflow `sent` is assigned only after the provider confirms
    # recipient delivery; API acceptance remains the `submitted` state.
    status_labels["sent"] = "تحویل‌شده به گیرنده"
    rows = []
    for item in raw_rows:
        organization_id = int(item.get("organization_id") or 0)
        organization = organization_by_id.get(organization_id)
        rows.append({
            **item,
            "wallet_net_toman": (item.get("wallet_charged_toman") or 0) - (item.get("wallet_refunded_toman") or 0),
            "wallet_balance_before_toman": item.get("wallet_balance_before_toman"),
            "wallet_balance_after_toman": item.get("wallet_balance_after_toman"),
            "organization": organization.name if organization else "-",
            "organization_owner_id": organization.owner_id if organization else None,
            "organization_sms_balance_toman": organization.sms_credit_balance_toman if organization else None,
            "organization_sms_balance_count": (
                int(organization.sms_credit_balance_toman // sms_unit_price)
                if organization and sms_unit_price > 0 else None
            ),
            "recipient_name": item.get("recipient_name") or "",
            "status": item.get("delivery_status") or "",
            "status_label": status_labels.get(item.get("delivery_status"), item.get("delivery_status") or "-"),
            "template_code": item.get("template_code") or item.get("pattern_code") or "",
            "error": _clean_sms_provider_error(item.get("error_message")),
        })
    attempted = summary["sent"] + summary["failed"]
    summary["success_rate"] = round((summary["sent"] * 100 / attempted), 1) if attempted else 0
    pagination_query = request.GET.copy()
    pagination_query.pop("page", None)
    return render(request, "saas/platform_sms_reports.html", {
        "summary": summary, "rows": rows, "organizations": organization_choices,
        "page_obj": page_obj, "pagination_query": pagination_query.urlencode(),
        "filters": {"status": status_filter, "organization": organization_filter, "template": template_filter, "q": search},
    })


def _platform_payment_filters(request):
    period = (request.GET.get("period") or "30").strip()
    if period not in {"7", "30", "90", "365", "all"}:
        period = "30"
    status_filter = (request.GET.get("status") or "").strip()
    if status_filter not in {"", "paid", "pending", "failed", "canceled", "expired"}:
        status_filter = ""
    type_filter = (request.GET.get("type") or "").strip()
    if type_filter not in {"", *TYPE_LABELS.keys()}:
        type_filter = ""
    gateway_filter = (request.GET.get("gateway") or "").strip()
    if gateway_filter not in {"", "zarinpal", "zibal", "sep", "mellat", "sadad"}:
        gateway_filter = ""
    organization_filter = only_digits(request.GET.get("organization"))
    organization_filter = int(organization_filter) if organization_filter else None
    search = normalize_digits(request.GET.get("q", "")).strip()[:120]
    return {
        "period": period,
        "status": status_filter,
        "type": type_filter,
        "gateway": gateway_filter,
        "organization": organization_filter,
        "q": search,
    }


def _reconcile_theft_payment_from_admin(request):
    organization_id = int(only_digits(request.POST.get("organization_id")) or 0)
    public_id = (request.POST.get("public_id") or "").strip()
    if not organization_id or not public_id:
        messages.error(request, "شناسه پنل یا تراکنش برای تطبیق ناقص است.")
        return
    with public_schema_context():
        organization = Organization.objects.filter(pk=organization_id).first()
    if not organization:
        messages.error(request, "پنل مرتبط با تراکنش پیدا نشد.")
        return
    try:
        with tenant_schema_context(organization.schema_name):
            payment = TheftReportPayment.all_objects.select_related("report").filter(public_id=public_id).first()
            if not payment:
                messages.error(request, "تراکنش ثبت سرقت در Schema انتخاب‌شده پیدا نشد.")
                return
            if payment.status == "paid" and payment.report_id:
                from repairs.views import _safe_theft_completion_notifications
                _safe_theft_completion_notifications(request, payment.report, payment=payment)
                messages.success(request, "تراکنش قبلاً نهایی شده بود؛ اعلان‌های آن دوباره بررسی شد.")
                return
            if not payment.verified_at or not (payment.reference_id or payment.sale_reference_id):
                messages.error(request, "این تراکنش هنوز مدرک تأیید درگاه ندارد و نباید دستی نهایی شود.")
                return
            from repairs.views import _create_theft_report_from_payload, _safe_theft_completion_notifications
            previous_organization = getattr(request, "organization", None)
            request.organization = organization
            try:
                with transaction.atomic():
                    locked = TheftReportPayment.all_objects.select_for_update().get(pk=payment.pk)
                    payload = locked.get_form_payload()
                    report, _created = _create_theft_report_from_payload(request, payload, payment=locked)
                    locked.status = "paid"
                    locked.report = report
                    locked.failure_message = ""
                    locked.reconciliation_required = False
                    locked.paid_at = locked.paid_at or locked.verified_at or timezone.now()
                    locked.save(update_fields=[
                        "status", "report", "failure_message", "reconciliation_required", "paid_at", "updated_at"
                    ])
                _safe_theft_completion_notifications(request, report, payment=locked)
            finally:
                request.organization = previous_organization
        with public_schema_context():
            PlatformAuditLog.objects.create(
                actor=request.user,
                action="theft_sighting_reported",
                organization=organization,
                description=f"تطبیق تراکنش ثبت سرقت {public_id} توسط سوپرادمین انجام شد.",
                ip_address=client_ip(request),
                metadata={"payment_public_id": public_id, "schema": organization.schema_name},
            )
        messages.success(request, "پرداخت تأییدشده تطبیق و گزارش سرقت نهایی شد.")
    except Exception:
        logger.exception("Admin theft payment reconciliation failed public_id=%s", public_id)
        messages.error(request, "تطبیق تراکنش انجام نشد. جزئیات فنی در گزارش سرور ثبت شد.")


def _csv_safe_cell(value):
    text = str(value if value is not None else "")
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


@platform_admin_required
def platform_payments(request):
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "reconcile_theft":
            _reconcile_theft_payment_from_admin(request)
        return redirect("saas:platform_payments")

    filters = _platform_payment_filters(request)
    report = collect_platform_payments(
        period=filters["period"],
        status_filter=filters["status"],
        type_filter=filters["type"],
        gateway_filter=filters["gateway"],
        organization_filter=filters["organization"],
        search=filters["q"],
    )
    report["tenant_scope_required"] = not bool(filters["organization"])
    if request.GET.get("export") == "csv":
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        export_stamp = timezone.localtime(timezone.now()).strftime("%Y%m%d-%H%M")
        response["Content-Disposition"] = f'attachment; filename="iranfixit-payments-{export_stamp}.csv"'
        response.write("\ufeff")
        writer = csv.writer(response)
        writer.writerow(["نوع", "پنل", "پرداخت‌کننده", "مبلغ تومان", "وضعیت", "درگاه", "شماره سفارش", "مرجع", "تاریخ ایجاد", "تاریخ پرداخت"])
        for row in report["rows"]:
            writer.writerow([_csv_safe_cell(value) for value in [
                row["source_label"], row["organization"], row["payer"], row["amount"],
                row["status_label"], row["gateway"], row["order_id"], row["reference"],
                row["created_at"].isoformat() if row["created_at"] else "",
                row["paid_at"].isoformat() if row["paid_at"] else "",
            ]])
        return response
    return render(request, "saas/platform_payments.html", {
        **report,
        "filters": filters,
        "type_choices": TYPE_LABELS,
    })


@platform_admin_required
def platform_sms_payments(request):
    """Compatibility route kept for old bookmarks."""
    return redirect("saas:platform_payments")


@platform_admin_required
def platform_sms_settings(request):
    provider = SmsProviderSetting.current()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "save_sms_provider":
            selected_provider = request.POST.get("provider", "mock")
            supported_providers = {"manual", "mock", "melipayamak", "maxsms"}
            if selected_provider not in supported_providers:
                messages.error(request, "سرویس پیامک انتخاب‌شده معتبر نیست.")
                return redirect("saas:platform_sms_settings")
            provider.provider = selected_provider
            provider.sender_number = normalize_digits(request.POST.get("sender_number", "")).strip()
            provider.api_username = normalize_digits(request.POST.get("api_username", "")).strip()
            incoming_secret = (request.POST.get("api_secret") or "").strip()
            incoming_key = (request.POST.get("api_key") or "").strip()
            if incoming_secret:
                provider.api_secret = incoming_secret
            if incoming_key:
                provider.api_key = incoming_key
            provider.api_base_url = (request.POST.get("api_base_url") or "").strip()
            provider.credit_api_url = (request.POST.get("credit_api_url") or "").strip()
            provider.dry_run = request.POST.get("dry_run") == "on"
            provider.ticket_sms_on_create = request.POST.get("ticket_sms_on_create") == "on"
            provider.ticket_sms_on_reply = request.POST.get("ticket_sms_on_reply") == "on"
            provider.ticket_sms_on_close = request.POST.get("ticket_sms_on_close") == "on"
            provider.ticket_admin_phone = normalize_phone(request.POST.get("ticket_admin_phone", ""))
            provider.default_country_prefix = only_digits(request.POST.get("default_country_prefix", "98")) or "98"
            provider.sms_unit_price_toman = positive_money(request.POST.get("sms_unit_price_toman"))
            provider.save()
            PlatformAuditLog.objects.create(actor=request.user, action="advertisement_updated", description="تنظیمات سراسری پنل پیامک ذخیره شد.", ip_address=client_ip(request))
            messages.success(request, "تنظیمات سراسری پنل پیامک ذخیره شد.")
            return redirect("saas:platform_sms_settings")
        if action == "refresh_sms_balance":
            result = get_sms_balance(provider, save=True)
            if result.success and result.balance is not None:
                messages.success(request, f"موجودی پنل بروزرسانی شد: {result.balance} {provider.get_last_credit_unit_display()}")
            elif result.success:
                messages.info(request, "ارتباط سرویس بررسی شد؛ موجودی قابل دریافت نبود.")
            else:
                messages.error(request, result.error)
            return redirect("saas:platform_sms_settings")
        if action == "test_sms_provider":
            recipient = normalize_phone(request.POST.get("test_recipient", ""))
            text = normalize_digits(request.POST.get("test_message", "")).strip() or "پیام تست سرویس پیامک ایران فیکسیت"
            result = send_sms(provider, recipient, text, refresh_balance=True)
            if result.success:
                messages.success(request, f"پیام تست با موفقیت ارسال شد. شناسه: {result.message_id}")
            else:
                messages.error(request, f"ارسال تست ناموفق بود: {result.error}")
            return redirect("saas:platform_sms_settings")
    return render(request, "saas/platform_sms_settings.html", {
        "provider": provider,
        "provider_choices": [choice for choice in SmsProviderSetting.PROVIDER if choice[0] in {"manual", "mock", "melipayamak", "maxsms"}],
    })


@platform_admin_required
def platform_sms_patterns(request):
    ensure_default_sms_templates()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "template_save":
            code = request.POST.get("code", "")
            if code not in SMS_PATTERN_CODES:
                messages.error(request, "این رویداد در کاتالوگ استاندارد پیامک وجود ندارد.")
                return redirect("saas:platform_sms_patterns")
            defaults = default_sms_templates().get(code, {"title": code, "body": ""})
            template, _ = sms_template_for_code(code, defaults)
            # Labels are canonical catalogue data; administrators edit the
            # message/provider pattern, not event taxonomy.
            title = SMS_PATTERN_TITLE_BY_CODE.get(code, template.title)
            body = normalize_digits(request.POST.get("body", template.body)).strip() or template.body
            send_mode = request.POST.get("send_mode", "text")
            if send_mode not in dict(SmsTemplate.SEND_MODE):
                messages.error(request, "روش ارسال قالب معتبر نیست.")
                return redirect("saas:platform_sms_patterns")
            pattern_code = normalize_digits(request.POST.get("pattern_code", "")).strip()
            pattern_variables = ",".join(sms_pattern_variable_order(body))
            valid, error = validate_sms_template_payload(body, send_mode, pattern_code, pattern_variables)
            if not valid:
                messages.error(request, error)
                return redirect("saas:platform_sms_patterns")
            if code in SMS_PLATFORM_CONTROLLED_CODES and request.POST.get("is_active") != "on":
                messages.error(request, "الگوهای احراز هویت و لینک پیگیری امنیتی قابل غیرفعال‌کردن نیستند.")
                return redirect("saas:platform_sms_patterns")
            try:
                upsert_global_sms_template(code, {
                    "title": title, "body": body, "send_mode": send_mode,
                    "pattern_code": pattern_code, "pattern_variables": pattern_variables,
                    "is_active": request.POST.get("is_active") == "on" or code in SMS_PLATFORM_CONTROLLED_CODES,
                    "control_policy": "platform" if code in SMS_PLATFORM_CONTROLLED_CODES else request.POST.get("control_policy") if request.POST.get("control_policy") in {"tenant", "platform"} else "tenant",
                })
            except IntegrityError:
                messages.error(request, "یک نسخه سازمانی با این کد وجود دارد؛ پترن سراسری جداگانه ذخیره نشد. صفحه را تازه کنید و دوباره تلاش کنید.")
                return redirect("saas:platform_sms_patterns")
            messages.success(request, "قالب سراسری و پترن پیامک بدون تغییر رکوردهای تعمیرگاه ذخیره شد.")
            return redirect("saas:platform_sms_patterns")
    with global_sms_template_context():
        templates = list(SmsTemplate.all_objects.filter(organization__isnull=True, code__in=SMS_PATTERN_CODES).order_by("code", "id"))
    category_rows = [{"key": key, "label": label} for key, label in SMS_PATTERN_CATEGORIES]
    for template in templates:
        template.ui_category = SMS_PATTERN_CATEGORY_BY_CODE.get(template.code, "")
        template.ui_title = SMS_PATTERN_TITLE_BY_CODE.get(template.code, template.title)
        template.tenant_controlled = template.code not in SMS_PLATFORM_CONTROLLED_CODES
    quick_variables_by_code = sms_quick_variables_by_code()
    for template in templates:
        template.quick_variables = quick_variables_by_code.get(template.code, [])
    pattern_groups = []
    for category in category_rows:
        rows = [template for template in templates if template.ui_category == category["key"]]
        if rows:
            pattern_groups.append({"key": category["key"], "label": category["label"], "templates": rows})
    return render(request, "saas/platform_sms_patterns.html", {
        "sms_templates": templates,
        "pattern_groups": pattern_groups,
        "pattern_categories": category_rows,
        "template_choices": SmsTemplate.CODE,
        "send_mode_choices": SmsTemplate.SEND_MODE,
        "control_policy_choices": SmsTemplate.CONTROL_POLICY,
        "platform_controlled_codes": SMS_PLATFORM_CONTROLLED_CODES,
        "allowed_variables": sorted(SMS_ALLOWED_VARIABLES),
        "allowed_variable_rows": [
            {"name": name, "label": SMS_VARIABLE_LABELS.get(name, name)}
            for name in sorted(SMS_ALLOWED_VARIABLES)
        ],
        "sms_library_variable_rows": sms_all_variable_rows(),
        "sms_variable_labels": {name: SMS_VARIABLE_LABELS.get(name, name) for name in SMS_ALLOWED_VARIABLES},
        "sms_quick_variables_by_code": {
            code: [row["name"] for row in rows]
            for code, rows in quick_variables_by_code.items()
        },
    })


@platform_admin_required
def platform_help_settings(request):
    setting = PlatformHelpSetting.current()
    if request.method == "POST":
        setting.financial_intro_title = normalize_digits(request.POST.get("financial_intro_title", "")).strip()[:180] or setting.financial_intro_title
        setting.financial_intro_body = normalize_digits(request.POST.get("financial_intro_body", "")).strip()
        setting.direct_cost_help = normalize_digits(request.POST.get("direct_cost_help", "")).strip()
        setting.net_profit_help = normalize_digits(request.POST.get("net_profit_help", "")).strip()
        setting.financial_setup_steps = [line.strip() for line in normalize_digits(request.POST.get("financial_setup_steps", "")).splitlines() if line.strip()][:20]
        setting.save()
        PlatformAuditLog.objects.create(actor=request.user, action="platform_settings_updated", description="متن راهنمای مالی سامانه بروزرسانی شد.", ip_address=client_ip(request))
        messages.success(request, "تنظیمات راهنما ذخیره شد.")
        return redirect("saas:platform_help_settings")
    return render(request, "saas/platform_help_settings.html", {"setting": setting, "steps_text": "\n".join(setting.financial_setup_steps or [])})


def _test_platform_ai_connection(setting):
    if not (setting.api_key or "").strip():
        return False, "API Key وارد نشده است."
    provider = (setting.provider or "openai").strip().lower()
    endpoints = {
        "openai": "https://api.openai.com/v1/models",
        "gemini": "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1",
        "groq": "https://api.groq.com/openai/v1/models",
        "openrouter": "https://openrouter.ai/api/v1/auth/key",
        "deepseek": "https://api.deepseek.com/models",
    }
    endpoint = endpoints.get(provider)
    if not endpoint:
        return False, "ارائه‌دهنده انتخاب‌شده پشتیبانی نمی‌شود."
    headers = {"Accept": "application/json"}
    if provider == "gemini":
        headers["x-goog-api-key"] = setting.api_key
    else:
        headers["Authorization"] = f"Bearer {setting.api_key}"
    if provider == "openrouter":
        headers.update({"HTTP-Referer": "https://iranfixit.ir", "X-Title": "IranFixit"})
    try:
        request = Request(endpoint, headers=headers, method="GET")
        with urlopen(request, timeout=min(max(5, int(setting.timeout_seconds or 30)), 30)) as response:
            if 200 <= int(getattr(response, "status", 200)) < 300:
                return True, ""
        return False, "سرویس پاسخ موفق برنگرداند."
    except HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8", errors="replace"))
            detail = payload.get("error") or payload.get("message") or {}
            if isinstance(detail, dict):
                detail = detail.get("message") or detail.get("status") or ""
        except (TypeError, ValueError, json.JSONDecodeError):
            detail = ""
        return False, str(detail or f"خطای HTTP {exc.code}")
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        return False, str(getattr(exc, "reason", "") or exc or "خطای شبکه")


@platform_admin_required
def platform_ai_settings(request):
    setting = PlatformAISetting.current()
    imei_setting = PlatformImeiProviderSetting.current()
    provider_choices = [
        ("openai", "OpenAI / ChatGPT"),
        ("gemini", "Google Gemini API"),
        ("groq", "GroqCloud"),
        ("openrouter", "OpenRouter"),
        ("deepseek", "DeepSeek API"),
    ]
    provider_defaults = {
        "openai": "gpt-4.1-mini",
        "gemini": "gemini-3.5-flash",
        "groq": "llama-3.1-70b-versatile",
        "openrouter": "openai/gpt-4.1-mini",
        "deepseek": "deepseek-chat",
    }
    if request.method == "POST":
        action = (request.POST.get("action") or "save").strip()
        if action in {"save_imei_provider", "test_imei_provider"}:
            previous_identity = (imei_setting.api_key, imei_setting.endpoint_url, imei_setting.is_enabled)
            supplied_key = (request.POST.get("imei_api_key") or "").strip()
            if request.POST.get("clear_imei_api_key") == "on":
                imei_setting.api_key = ""
            elif supplied_key:
                imei_setting.api_key = supplied_key[:260]
            imei_setting.endpoint_url = (
                request.POST.get("imei_endpoint_url")
                or imei_setting.endpoint_url
                or "https://alpha.imeicheck.com/api/free_with_key/modelBrandName?key={token}&imei={imei}&format=json"
            ).strip()[:500]
            imei_setting.timeout_seconds = max(2, min(20, int(only_digits(request.POST.get("imei_timeout_seconds")) or 6)))
            imei_setting.is_enabled = request.POST.get("imei_is_enabled") == "on"
            if previous_identity != (imei_setting.api_key, imei_setting.endpoint_url, imei_setting.is_enabled):
                imei_setting.last_connection_status = "unknown"
                imei_setting.last_connection_checked_at = None
                imei_setting.last_connection_error = ""
            imei_setting.save()
            if action == "test_imei_provider":
                test_imei = only_digits(request.POST.get("imei_test_value"))
                if len(test_imei) != 15:
                    messages.error(request, "برای آزمایش Alpha یک IMEI معتبر ۱۵ رقمی وارد کنید.")
                    return redirect("saas:platform_ai_settings")
                from repairs.views import lookup_tac_external

                identity, diagnostics = lookup_tac_external(test_imei, with_diagnostics=True)
                imei_setting.last_connection_status = "connected" if identity else "failed"
                imei_setting.last_connection_checked_at = timezone.now()
                imei_setting.last_connection_error = "" if identity else (diagnostics.get("message") or "پاسخ معتبر دریافت نشد.")[:500]
                imei_setting.save(update_fields=[
                    "last_connection_status", "last_connection_checked_at",
                    "last_connection_error", "updated_at",
                ])
                if identity:
                    messages.success(request, f"اتصال Alpha برقرار است: {identity.get('brand', '')} {identity.get('model', '')}".strip())
                else:
                    messages.error(request, f"آزمایش Alpha ناموفق بود: {imei_setting.last_connection_error}")
            else:
                messages.success(request, "تنظیمات Alpha IMEICheck ذخیره شد.")
            return redirect("saas:platform_ai_settings")
        previous_connection_identity = (setting.provider, setting.model, setting.api_key)
        provider = (request.POST.get("provider") or "openai").strip()
        if provider not in dict(provider_choices):
            provider = "openai"
        setting.provider = provider
        setting.model = (request.POST.get("model") or provider_defaults[provider]).strip()[:80]
        api_key = (request.POST.get("api_key") or "").strip()
        if api_key:
            setting.api_key = api_key
        setting.system_prompt = normalize_digits(request.POST.get("system_prompt") or setting.system_prompt).strip()
        setting.timeout_seconds = int(only_digits(request.POST.get("timeout_seconds")) or 30)
        setting.max_output_tokens = int(only_digits(request.POST.get("max_output_tokens")) or 900)
        setting.is_enabled = request.POST.get("is_enabled") == "on"
        if previous_connection_identity != (setting.provider, setting.model, setting.api_key):
            setting.last_connection_status = "unknown"
            setting.last_connection_checked_at = None
            setting.last_connection_error = ""
        setting.save()
        if action == "test_connection":
            connected, connection_error = _test_platform_ai_connection(setting)
            setting.last_connection_status = "connected" if connected else "failed"
            setting.last_connection_checked_at = timezone.now()
            setting.last_connection_error = connection_error[:500]
            setting.save(update_fields=[
                "last_connection_status", "last_connection_checked_at",
                "last_connection_error", "updated_at",
            ])
            if connected:
                messages.success(request, "اتصال سرویس هوش مصنوعی با موفقیت آزمایش شد.")
            else:
                messages.error(request, f"اتصال سرویس هوش مصنوعی ناموفق بود: {connection_error}")
            return redirect("saas:platform_ai_settings")
        messages.success(request, "تنظیمات راهنمایی با هوش مصنوعی ذخیره شد.")
        return redirect("saas:platform_ai_settings")
    return render(
        request,
        "saas/platform_ai_settings.html",
        {
            "setting": setting,
            "imei_setting": imei_setting,
            "provider_choices": provider_choices,
            "provider_defaults_json": json.dumps(provider_defaults, ensure_ascii=False),
        },
    )


def _ticket_organization_for_user(user, request=None):
    organization = getattr(request, "organization", None) if request else None
    if organization:
        return organization
    profile = getattr(user, "saas_profile", None)
    role_map = {
        "workshop_owner": Organization.TYPE_WORKSHOP,
        "supplier": Organization.TYPE_SUPPLIER,
        "warranty_company": Organization.TYPE_WARRANTY,
        "courier": Organization.TYPE_COURIER,
    }
    target_type = role_map.get(getattr(profile, "public_role", ""))
    return business_organization_for_user(user, target_type, create_if_missing=False) if target_type else None


def _phone_for_user(user):
    if not user:
        return ""
    profile = getattr(user, "saas_profile", None)
    phone = getattr(profile, "phone", "") if profile else ""
    return normalize_phone(phone or getattr(user, "username", ""))


def _ticket_admin_phones():
    configured_phone = normalize_phone(SmsProviderSetting.current().ticket_admin_phone)
    phones = set(
        AccountProfile.objects.filter(user__is_superuser=True, phone__gt="")
        .values_list("phone", flat=True)
    )
    phones.update(
        AccountProfile.objects.filter(public_role="platform_admin", status="active", phone__gt="")
        .values_list("phone", flat=True)
    )
    if configured_phone:
        phones.add(configured_phone)
    return [normalize_phone(phone) for phone in phones if normalize_phone(phone)]


def _send_ticket_sms(ticket, event, actor=None):
    provider = SmsProviderSetting.current()
    enabled = {
        "create": provider.ticket_sms_on_create,
        "reply": provider.ticket_sms_on_reply,
        "close": provider.ticket_sms_on_close,
    }.get(event, False)
    if not enabled:
        return
    code = f"#{ticket.id}"
    panel_name = ticket.organization.name if ticket.organization_id else "پنل کاربر"
    template_code = "ticket_created"
    if event == "create":
        recipients = _ticket_admin_phones()
        text = f"تیکت جدید {code} از {panel_name}: {ticket.title}"
        organization = None
    elif event == "reply":
        template_code = "ticket_reply"
        if actor and actor.is_superuser:
            template_code = "ticket_reply_admin"
            recipients = [_phone_for_user(ticket.created_by)]
            text = f"پاسخ جدید برای تیکت {code}: {ticket.title}"
            organization = ticket.organization
        else:
            recipients = _ticket_admin_phones()
            text = f"پاسخ کاربر در تیکت {code} از {panel_name}: {ticket.title}"
            organization = None
    elif event == "close":
        template_code = "ticket_closed"
        recipients = [_phone_for_user(ticket.created_by)]
        text = f"تیکت {code} بسته/حل شد: {ticket.title}"
        organization = ticket.organization
    else:
        return
    rendered = render_configured_sms(
        template_code,
        {"ticket_code": code, "ticket_title": ticket.title, "panel_name": panel_name},
        fallback_body=text,
    )
    for recipient in [phone for phone in recipients if phone]:
        send_sms(
            provider, recipient, rendered.body[:280], refresh_balance=True,
            organization=organization, pattern_code=rendered.pattern_code,
            pattern_params=rendered.pattern_params,
        )


def _create_ticket_message(request, ticket, body, *, sender_is_admin=False):
    if ticket.is_closed:
        raise ValidationError("این تیکت بسته شده است؛ گفتگو باید در یک تیکت جدید ادامه پیدا کند.")
    moderation = validate_chat_message(body)
    if not moderation.ok:
        raise ValidationError(moderation.reason)
    message = SupportTicketMessage(
        ticket=ticket,
        sender=request.user,
        sender_is_admin=sender_is_admin,
        body=normalize_digits(body).strip(),
        ip_address=request.META.get("REMOTE_ADDR") or None,
        user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:260],
    )
    attachment = request.FILES.get("attachment")
    if attachment:
        upload_error = validate_image_upload(attachment)
        if upload_error:
            raise ValidationError(upload_error)
        message.attachment = attachment
    message.save()
    ticket.touch_from_message(sender_is_admin=sender_is_admin)
    return message


@login_required(login_url="/login/")
def support_tickets(request):
    if request.user.is_superuser:
        return redirect("saas:admin_tickets")
    organization = _ticket_organization_for_user(request.user, request)
    if request.method == "POST":
        title = normalize_digits(request.POST.get("title", "")).strip()
        body = normalize_digits(request.POST.get("body", "")).strip()
        category = request.POST.get("category") or "support"
        priority = request.POST.get("priority") or "normal"
        if category not in dict(SupportTicket.CATEGORY_CHOICES):
            category = "support"
        if priority not in dict(SupportTicket.PRIORITY_CHOICES):
            priority = "normal"
        if len(title) < 3 or len(body) < 3:
            messages.error(request, "عنوان و متن تیکت باید کامل وارد شود.")
        else:
            try:
                with transaction.atomic():
                    ticket = SupportTicket.objects.create(
                        organization=organization,
                        created_by=request.user,
                        title=title[:180],
                        category=category,
                        priority=priority,
                        status=SupportTicket.STATUS_OPEN,
                    )
                    _create_ticket_message(request, ticket, body, sender_is_admin=False)
                    _send_ticket_sms(ticket, "create", request.user)
                return redirect("saas:support_ticket_detail", public_id=ticket.public_id)
            except ValidationError as exc:
                messages.error(request, "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc))
    tickets_qs = (
        SupportTicket.objects.filter(created_by=request.user)
        .select_related("organization")
        .annotate(message_count=Count("messages"))
        .order_by("-last_message_at", "-id")
    )
    ticket_page = Paginator(tickets_qs, 20).get_page(request.GET.get("page") or 1)
    stats = {
        "open": SupportTicket.objects.filter(created_by=request.user).exclude(status__in=[SupportTicket.STATUS_RESOLVED, SupportTicket.STATUS_CLOSED]).count(),
        "waiting": SupportTicket.objects.filter(created_by=request.user, status=SupportTicket.STATUS_PENDING_USER).count(),
        "resolved": SupportTicket.objects.filter(created_by=request.user, status__in=[SupportTicket.STATUS_RESOLVED, SupportTicket.STATUS_CLOSED]).count(),
    }
    return render(request, "saas/support_tickets.html", {
        "tickets": ticket_page.object_list,
        "page_obj": ticket_page,
        "stats": stats,
        "category_choices": SupportTicket.CATEGORY_CHOICES,
        "priority_choices": SupportTicket.PRIORITY_CHOICES,
        "support_organization": organization,
    })



def parse_ticket_technical_report(body: str):
    text = str(body or "").replace("\r\n", "\n")
    labels = ["Method", "Path", "Referer", "User-Agent", "IP", "User ID", "Request Debug", "Exception Type", "Exception", "Schema", "Organization ID", "Application Frame", "Traceback"]
    if "Exception Type:" not in text and "Traceback:" not in text:
        return None
    pattern = re.compile(r"(?m)(?:^|\n|\s)(" + "|".join(re.escape(item) for item in labels) + r"):\s*")
    matches = list(pattern.finditer(text))
    fields = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        fields[match.group(1)] = text[match.end():end].strip()
    return {
        "fields": fields,
        "exception_type": fields.get("Exception Type", "خطای فنی"),
        "exception": fields.get("Exception", ""),
        "traceback": fields.get("Traceback", ""),
        "raw": text,
    }


def ticket_messages_with_reports(ticket, *, include_internal=False):
    all_rows = list(ticket.messages.select_related("sender").order_by("created_at", "id"))
    diagnostic_rows = [
        row for row in all_rows
        if (row.body or "").startswith("[IRANFIXIT_INTERNAL_DIAGNOSTIC]")
    ]
    # Raw traceback never belongs in the conversation stream, even for superadmins.
    rows = [row for row in all_rows if row not in diagnostic_rows]
    for row in rows:
        raw_body = str(row.body or "")
        is_system_error = raw_body.startswith("[IRANFIXIT_SYSTEM_ERROR]") or raw_body.startswith("گزارش خودکار محل عیب")
        row.is_system_error = is_system_error
        row.display_body = raw_body.removeprefix("[IRANFIXIT_SYSTEM_ERROR]\n") if is_system_error else raw_body
    reports = []
    if include_internal:
        for message in diagnostic_rows:
            report = parse_ticket_technical_report(message.body)
            if report:
                reports.append({"message": message, **report})
    return rows, reports


@login_required(login_url="/login/")
def support_ticket_detail(request, public_id):
    if request.user.is_superuser:
        ticket = get_object_or_404(SupportTicket.objects.select_related("organization", "created_by"), public_id=public_id)
    else:
        ticket = get_object_or_404(SupportTicket.objects.select_related("organization", "created_by"), public_id=public_id, created_by=request.user)
    if request.method == "POST":
        action = request.POST.get("action") or "reply"
        if action == "reply":
            body = request.POST.get("body", "")
            if len(normalize_digits(body).strip()) < 2:
                messages.error(request, "متن پیام را وارد کنید.")
            else:
                try:
                    _create_ticket_message(request, ticket, body, sender_is_admin=request.user.is_superuser)
                    _send_ticket_sms(ticket, "reply", request.user)
                except ValidationError as exc:
                    messages.error(request, "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc))
        elif action == "close" and not request.user.is_superuser:
            ticket.status = SupportTicket.STATUS_CLOSED
            ticket.save(update_fields=["status", "updated_at"])
            _send_ticket_sms(ticket, "close", request.user)
            messages.success(request, "تیکت بسته شد.")
        return redirect("saas:support_ticket_detail", public_id=ticket.public_id)
    now = timezone.now()
    if request.user.is_superuser:
        ticket.last_admin_seen_at = now
        ticket.save(update_fields=["last_admin_seen_at", "updated_at"])
    else:
        ticket.last_user_seen_at = now
        ticket.save(update_fields=["last_user_seen_at", "updated_at"])
    messages_list, technical_reports = ticket_messages_with_reports(ticket, include_internal=request.user.is_superuser)
    return render(request, "saas/support_ticket_detail.html", {
        "ticket": ticket, "messages_list": messages_list,
        "message_count": len(messages_list), "technical_reports": technical_reports,
        "status_choices": SupportTicket.STATUS_CHOICES,
        "can_manage_ticket_status": False,
        "can_update_ticket_state": not ticket.is_closed,
        "can_reply_to_ticket": not ticket.is_closed,
    })


@platform_admin_required
def admin_tickets(request):
    status_filter = request.GET.get("status") or ""
    q = normalize_digits(request.GET.get("q", "")).strip()
    tickets = SupportTicket.objects.select_related("organization", "created_by", "assigned_to").prefetch_related("messages").order_by("-last_message_at")
    if status_filter:
        tickets = tickets.filter(status=status_filter)
    if q:
        tickets = tickets.filter(Q(title__icontains=q) | Q(created_by__username__icontains=q) | Q(created_by__first_name__icontains=q) | Q(created_by__last_name__icontains=q) | Q(organization__name__icontains=q))
    stats = {
        "waiting_admin": SupportTicket.objects.filter(status__in=[SupportTicket.STATUS_OPEN, SupportTicket.STATUS_PENDING_ADMIN]).count(),
        "waiting_user": SupportTicket.objects.filter(status=SupportTicket.STATUS_PENDING_USER).count(),
        "resolved": SupportTicket.objects.filter(status__in=[SupportTicket.STATUS_RESOLVED, SupportTicket.STATUS_CLOSED]).count(),
        "urgent": SupportTicket.objects.filter(priority="urgent").exclude(status__in=[SupportTicket.STATUS_RESOLVED, SupportTicket.STATUS_CLOSED]).count(),
    }
    ticket_page = Paginator(tickets, 20).get_page(request.GET.get("page") or 1)
    for ticket in ticket_page.object_list:
        creator = ticket.created_by
        reporter_scope = (ticket.metadata or {}).get("reporter_scope", "")
        ticket.creator_label = (
            ((creator.get_full_name() or "").strip() or creator.get_username())
            if creator else "گزارش عمومی ناشناس"
            if reporter_scope == "anonymous" or (ticket.metadata or {}).get("source") == "error_report"
            else "گزارش خودکار سامانه"
        )
        ticket.panel_label = (
            ticket.organization.name
            if ticket.organization_id
            else "رخداد عمومی (بدون حساب واردشده)"
            if reporter_scope == "anonymous" or (ticket.metadata or {}).get("source") == "error_report"
            else "بدون پنل"
        )
    return render(request, "saas/admin_tickets.html", {
        "tickets": ticket_page.object_list,
        "page_obj": ticket_page,
        "stats": stats,
        "status_choices": SupportTicket.STATUS_CHOICES,
        "can_manage_ticket_status": True,
        "can_update_ticket_state": True,
        "filters": {"status": status_filter, "q": q},
        "admin_panel_origin": f"https://{settings.ROLE_PANEL_DOMAINS.get('admin')}" if settings.ROLE_PANEL_DOMAINS.get("admin") else "",
    })


@platform_admin_required
def admin_ticket_detail(request, public_id):
    ticket = get_object_or_404(SupportTicket.objects.select_related("organization", "created_by", "assigned_to"), public_id=public_id)
    if request.method == "POST":
        action = request.POST.get("action") or "reply"
        if action == "reply":
            body = request.POST.get("body", "")
            if len(normalize_digits(body).strip()) < 2:
                messages.error(request, "متن پاسخ را وارد کنید.")
            else:
                try:
                    _create_ticket_message(request, ticket, body, sender_is_admin=True)
                    ticket.assigned_to = request.user
                    ticket.save(update_fields=["assigned_to", "updated_at"])
                    _send_ticket_sms(ticket, "reply", request.user)
                    messages.success(request, "پاسخ سوپرادمین ثبت شد.")
                except ValidationError as exc:
                    messages.error(request, "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc))
        elif action in {"set_status", "resolve"}:
            status = request.POST.get("status") or (SupportTicket.STATUS_RESOLVED if action == "resolve" else ticket.status)
            if status in dict(SupportTicket.STATUS_CHOICES):
                ticket.status = status
                ticket.assigned_to = request.user
                ticket.save(update_fields=["status", "assigned_to", "updated_at"])
                if status in {SupportTicket.STATUS_RESOLVED, SupportTicket.STATUS_CLOSED}:
                    _send_ticket_sms(ticket, "close", request.user)
                messages.success(request, "وضعیت تیکت بروزرسانی شد.")
        return redirect("saas:admin_ticket_detail", public_id=ticket.public_id)
    ticket.last_admin_seen_at = timezone.now()
    ticket.save(update_fields=["last_admin_seen_at", "updated_at"])
    messages_list, technical_reports = ticket_messages_with_reports(ticket, include_internal=True)
    reporter_scope = (ticket.metadata or {}).get("reporter_scope", "")
    ticket.panel_label = (
        ticket.organization.name
        if ticket.organization_id
        else "رخداد عمومی (بدون حساب واردشده)"
        if reporter_scope == "anonymous" or (ticket.metadata or {}).get("source") == "error_report"
        else "بدون پنل"
    )
    ticket.creator_label = (
        ((ticket.created_by.get_full_name() or "").strip() or ticket.created_by.get_username())
        if ticket.created_by_id
        else "گزارش عمومی ناشناس"
        if reporter_scope == "anonymous" or (ticket.metadata or {}).get("source") == "error_report"
        else "سامانه / کاربر حذف‌شده"
    )
    first_admin_reply = not ticket.messages.filter(sender_is_admin=True).exists()
    return render(request, "saas/admin_ticket_detail.html", {
        "ticket": ticket, "messages_list": messages_list,
        "message_count": len(messages_list), "technical_reports": technical_reports,
        "status_choices": SupportTicket.STATUS_CHOICES,
        "can_manage_ticket_status": True,
        "can_update_ticket_state": True,
        "can_reply_to_ticket": not ticket.is_closed,
        "first_admin_reply": first_admin_reply,
    })


def _ai_issue_report_summary(item):
    device = " ".join(part for part in [item.device_brand, item.device_model] if part).strip()
    if not device and getattr(item, "repair_id", None):
        repair_device = getattr(getattr(item, "repair", None), "device", None)
        if repair_device:
            device = " ".join(part for part in [repair_device.brand, repair_device.marketing_name or repair_device.model] if part).strip()
    raw_lines = [
        line.strip(" -•\t")
        for line in normalize_digits(item.issue_text or "").replace("\r", "\n").split("\n")
        if line.strip(" -•\t")
    ]
    issue_lines = []
    physical_lines = []
    physical_keywords = ("ظاهر", "بدنه", "شکست", "ترک", "خط و خش", "آب", "ضربه", "صفحه", "قاب", "رطوبت")
    issue_keywords = ("عیب", "ایراد", "مشکل", "خاموش", "شارژ", "آنتن", "تصویر", "صدا", "دوربین", "باتری", "لمس")
    for line in raw_lines:
        if any(key in line for key in physical_keywords):
            physical_lines.append(line)
        elif any(key in line for key in issue_keywords) or not issue_lines:
            issue_lines.append(line)
    return "\n".join([
        f"نوع عیب: {', '.join(issue_lines[:2]) if issue_lines else 'ثبت نشده'}",
        f"مدل گوشی: {device or 'نامشخص'}",
        f"وضعیت ظاهری: {', '.join(physical_lines[:2]) if physical_lines else 'ثبت نشده'}",
    ])


@platform_admin_required
def ai_reports(request):
    if request.method == "POST":
        org_id = only_digits(request.POST.get("organization_id"))
        guidance_id = only_digits(request.POST.get("guidance_id"))
        answer = normalize_digits(request.POST.get("answer", "")).strip()
        if not answer:
            messages.error(request, "متن پاسخ قابل ذخیره نیست.")
            return redirect("saas:ai_reports")
        org = get_object_or_404(Organization, pk=org_id)
        with _schema_context_for(org.schema_name):
            guidance = get_object_or_404(AIRepairGuidance, pk=guidance_id)
            guidance.answer = answer
            guidance.source = "admin_edit"
            guidance.last_error = ""
            guidance.save(update_fields=["answer", "source", "last_error", "updated_at"])
        messages.success(request, "پاسخ ذخیره‌شده هوش مصنوعی ویرایش شد.")
        return redirect("saas:ai_reports")

    q = normalize_digits(request.GET.get("q", "")).strip()
    rows = []
    stats = Counter()
    for org in Organization.objects.exclude(schema_name="").only("id", "name", "schema_name", "organization_type"):
        try:
            with _schema_context_for(org.schema_name):
                qs = AIRepairGuidance.objects.select_related("user", "repair", "repair__device").order_by("-updated_at")
                if q:
                    qs = qs.filter(Q(device_brand__icontains=q) | Q(device_model__icontains=q) | Q(issue_text__icontains=q) | Q(answer__icontains=q))
                stats["total"] += AIRepairGuidance.objects.count()
                stats["liked"] += AIRepairGuidance.objects.filter(likes__gt=0).count()
                stats["errors"] += AIRepairGuidance.objects.exclude(last_error="").count()
                for item in qs[:30]:
                    rows.append({
                        "organization_id": org.id,
                        "organization_name": org.name,
                        "organization_type": org.get_organization_type_display(),
                        "id": item.id,
                        "user": item.user.get_full_name() or item.user.username if item.user_id else "-",
                        "repair_code": getattr(item.repair, "code", "") if item.repair_id else "",
                        "device": f"{item.device_brand} {item.device_model}".strip() or "نامشخص",
                        "issue": _ai_issue_report_summary(item),
                        "answer": item.answer,
                        "source": item.source,
                        "likes": item.likes,
                        "dislikes": item.dislikes,
                        "request_count": item.request_count,
                        "last_error": item.last_error,
                        "updated_at": item.updated_at,
                    })
        except Exception as exc:
            stats["tenant_errors"] += 1
            rows.append({
                "organization_id": org.id,
                "organization_name": org.name,
                "organization_type": org.get_organization_type_display(),
                "id": "",
                "user": "-",
                "repair_code": "",
                "device": "خطای خواندن schema",
                "issue": str(exc)[:220],
                "answer": "",
                "source": "error",
                "likes": 0,
                "dislikes": 0,
                "request_count": 0,
                "last_error": str(exc)[:500],
                "updated_at": timezone.now(),
            })
    rows.sort(key=lambda item: item["updated_at"], reverse=True)
    return render(request, "saas/ai_reports.html", {"rows": rows[:180], "stats": stats, "q": q})


def _valid_device_model_edit_sibling(item):
    """Return the single usable twin for an imported, untyped model row.

    Older catalogue imports can leave an untyped duplicate beside the current
    canonical model. The old row cannot pass the required device-type checks,
    while changing its type collides with the unique catalogue constraint.
    Redirecting to a unique typed sibling lets admins edit the actual record
    without deleting or silently merging historical references.
    """
    if not item or item.item_type != "device_model":
        return None
    active_types = PlatformCatalogItem.objects.filter(
        item_type="device_type", is_active=True
    ).values_list("name", flat=True)
    siblings = list(
        PlatformCatalogItem.objects.filter(
            item_type="device_model",
            is_active=True,
            name__iexact=item.name,
            parent_name__iexact=item.parent_name,
            category__in=active_types,
            parent__item_type="device_brand",
            parent__name__iexact=item.parent_name,
        ).exclude(pk=item.pk).order_by("id")[:2]
    )
    return siblings[0] if len(siblings) == 1 else None


@platform_admin_required
def catalog_controls(request, control_key=None):
    ensure_default_plans()
    valid_item_types = dict(PlatformCatalogItem.TYPE_CHOICES)
    if control_key is None and request.method == "GET":
        legacy_key = (request.GET.get("type") or "customer_issue").strip()
        if legacy_key == "device_brand" and request.GET.get("tac_q"):
            legacy_key = "imei"
        if legacy_key not in valid_item_types and legacy_key not in {"imei", "tac"}:
            legacy_key = "customer_issue"
        query = request.GET.copy()
        query.pop("type", None)
        target = reverse("saas:catalog_control_page", kwargs={"control_key": legacy_key})
        return redirect(f"{target}?{query.urlencode()}" if query else target)
    requested_key = control_key or (request.POST.get("control_key") or request.POST.get("item_type") or "customer_issue")
    if requested_key not in valid_item_types and requested_key not in {"imei", "tac"}:
        raise Http404("بخش مرکز کنترل پیدا نشد.")
    item_type = "device_brand" if requested_key in {"imei", "tac"} else requested_key
    is_imei_page = requested_key == "imei"
    is_tac_page = requested_key == "tac"
    is_identity_page = is_imei_page or is_tac_page
    if request.method == "POST":
        action = request.POST.get("action")
        tac_actions = {"save_tac", "approve_tac", "delete_tac"}
        item_actions = {"save_item", "toggle_item", "delete_item"}
        if (is_identity_page and action not in tac_actions) or (not is_identity_page and action not in item_actions):
            messages.error(request, "عملیات ارسالی با صفحه فعلی مرکز کنترل سازگار نیست.")
            return redirect("saas:catalog_control_page", control_key=requested_key)
        if action == "save_item":
            item_id = request.POST.get("item_id")
            item = get_object_or_404(PlatformCatalogItem, pk=item_id, item_type=item_type) if item_id else PlatformCatalogItem()
            if item.pk and item_type == "device_model" and (not item.category or not item.parent_id):
                item = _valid_device_model_edit_sibling(item) or item
            previous_name = item.name if item.pk else ""
            is_new_item = not bool(item.pk)
            save_item_succeeded = False
            item.item_type = item_type
            item.name = (request.POST.get("name") or "").strip()
            submitted_code = (request.POST.get("code") or "").strip()
            if item_type == "part_item":
                # SKU is an internal stable identifier; the operator should not need to invent it.
                item.code = (submitted_code or item.code or f"PART-{secrets.token_hex(5)}").upper()
            else:
                item.code = submitted_code
            if "category" in request.POST or is_new_item:
                item.category = (request.POST.get("category") or "").strip()
            if item_type == "part_category":
                # Part categories describe a device type, not a brand/model family.
                item.parent_name = ""
            elif "parent_name" in request.POST or is_new_item:
                item.parent_name = (request.POST.get("parent_name") or "").strip()
            item.factory_model_name = (request.POST.get("factory_model_name") or "").strip()
            item.description = (request.POST.get("description") or "").strip()
            item.image_url = (request.POST.get("image_url") or "").strip()
            item.seo_title = (request.POST.get("seo_title") or "").strip()
            item.seo_description = (request.POST.get("seo_description") or "").strip()
            item.seo_keywords = (request.POST.get("seo_keywords") or "").strip()
            item.seo_local_focus = (request.POST.get("seo_local_focus") or "").strip()
            image_file = request.FILES.get("image_file")
            if image_file:
                upload_error = validate_image_upload(image_file)
                if upload_error:
                    messages.error(request, upload_error)
                    target = reverse("saas:catalog_control_page", kwargs={"control_key": requested_key})
                    return redirect(f"{target}?edit={item.pk}" if item.pk else target)
                try:
                    item.image_file = image_file
                except ValidationError as exc:
                    messages.error(request, "; ".join(exc.messages))
                    target = reverse("saas:catalog_control_page", kwargs={"control_key": requested_key})
                    return redirect(f"{target}?edit={item.pk}" if item.pk else target)
            if item_type == "part_item":
                submitted_quality = (request.POST.get("part_quality") or "").strip()
                valid_qualities = set(PlatformCatalogItem.objects.filter(item_type="part_quality", is_active=True).values_list("name", flat=True))
                if not submitted_quality or submitted_quality not in valid_qualities:
                    messages.error(request, "کیفیت قطعه باید از فهرست فعال مرکز کنترل انتخاب شود.")
                    target = reverse("saas:catalog_control_page", kwargs={"control_key": requested_key})
                    return redirect(f"{target}?edit={item.pk}" if item.pk else target)
                item.part_quality = submitted_quality
                selected_features = list(dict.fromkeys(x.strip() for x in request.POST.getlist("physical_features") if x.strip()))
                valid_features = set(PlatformCatalogItem.objects.filter(item_type="part_feature", is_active=True).values_list("name", flat=True))
                if any(value not in valid_features for value in selected_features):
                    messages.error(request, "ویژگی قطعه باید از فهرست فعال مرکز کنترل انتخاب شود.")
                    target = reverse("saas:catalog_control_page", kwargs={"control_key": requested_key})
                    return redirect(f"{target}?edit={item.pk}" if item.pk else target)
                item.physical_features = ", ".join(selected_features)
                item.compatible_brands = item.parent_name
                item.compatible_models = ", ".join(
                    dict.fromkeys(x.strip() for x in request.POST.getlist("compatible_models") if x.strip())
                )
                selected_colors = list(dict.fromkeys(x.strip() for x in request.POST.getlist("color_options") if x.strip()))
                valid_colors = set(PlatformCatalogItem.objects.filter(item_type="device_color", is_active=True).values_list("name", flat=True))
                if any(value not in valid_colors for value in selected_colors):
                    messages.error(request, "رنگ قطعه باید از فهرست فعال مرکز کنترل انتخاب شود.")
                    target = reverse("saas:catalog_control_page", kwargs={"control_key": requested_key})
                    return redirect(f"{target}?edit={item.pk}" if item.pk else target)
                item.has_color_variant = request.POST.get("has_color_variant") == "on"
                item.color_options = ", ".join(selected_colors) if item.has_color_variant else ""
                if item.has_color_variant and not selected_colors:
                    messages.error(request, "برای قطعه رنگ‌دار دست‌کم یک رنگ مرکزی انتخاب کنید.")
                    target = reverse("saas:catalog_control_page", kwargs={"control_key": requested_key})
                    return redirect(f"{target}?edit={item.pk}" if item.pk else target)
            elif item_type == "part_category":
                item.part_quality = ""
                item.physical_features = ""
                item.compatible_brands = ""
                item.compatible_models = ""
                item.has_color_variant = False
                item.color_options = ""
            item.is_active = True if item_type == "part_item" else request.POST.get("is_active") == "on"
            try:
                item.sort_order = max(int(request.POST.get("sort_order") or 0), 0)
            except ValueError:
                item.sort_order = 0
            invalid_master_refs = False
            if item_type == "part_item":
                valid_brands = set(PlatformCatalogItem.objects.filter(item_type="device_brand", is_active=True).values_list("name", flat=True))
                submitted_models = [value.strip() for value in request.POST.getlist("compatible_models") if value.strip()]
                valid_models = set(
                    PlatformCatalogItem.objects.filter(
                        item_type="device_model",
                        is_active=True,
                        parent_name=item.parent_name,
                    ).values_list("name", flat=True)
                )
                # A part is tied to one central brand and one or more models of that brand.
                invalid_master_refs = (
                    not item.parent_name
                    or item.parent_name not in valid_brands
                    or not submitted_models
                    or any(value not in valid_models for value in submitted_models)
                )
            elif item_type == "device_model":
                valid_brands = set(PlatformCatalogItem.objects.filter(item_type="device_brand", is_active=True).values_list("name", flat=True))
                valid_device_types = set(PlatformCatalogItem.objects.filter(item_type="device_type", is_active=True).values_list("name", flat=True))
                item.parent = PlatformCatalogItem.objects.filter(
                    item_type="device_brand", is_active=True, name__iexact=item.parent_name
                ).first() if item.parent_name else None
                invalid_master_refs = (
                    not item.parent_name
                    or item.parent_name not in valid_brands
                    or not item.parent_id
                    or not item.category
                    or item.category not in valid_device_types
                )
            elif item_type == "part_category":
                valid_device_types = set(PlatformCatalogItem.objects.filter(item_type="device_type", is_active=True).values_list("name", flat=True))
                invalid_master_refs = not item.category or item.category not in valid_device_types
            if item.item_type not in dict(PlatformCatalogItem.TYPE_CHOICES):
                messages.error(request, "نوع کاتالوگ معتبر نیست.")
            elif not item.name:
                messages.error(request, "عنوان آیتم الزامی است.")
            elif item.item_type == "part_category" and invalid_master_refs:
                messages.error(request, "برای دسته قطعه باید نوع دستگاه فعال از مخزن واحد انتخاب شود.")
            elif item.item_type == "part_item" and not PlatformCatalogItem.objects.filter(item_type="part_category", name=item.category, is_active=True).exists():
                messages.error(request, "برای قطعه باید یک دسته فعال از مخزن واحد مرکز کنترل انتخاب شود.")
            elif item.item_type == "part_item" and item.parent_name and not PlatformCatalogItem.objects.filter(item_type="device_brand", name=item.parent_name, is_active=True).exists():
                messages.error(request, "برای قطعه باید برند والد از مخزن برندهای سوپرادمین انتخاب شود.")
            elif item.item_type == "part_item" and item.code and PlatformCatalogItem.objects.exclude(pk=item.pk).filter(item_type="part_item", code__iexact=item.code).exists():
                messages.error(request, "این شناسه داخلی قبلاً برای قطعه دیگری ثبت شده است.")
            elif item.item_type == "part_item" and invalid_master_refs:
                messages.error(request, "برند و مدل‌های قطعه باید از مخزن مرکزی انتخاب شوند و تمام مدل‌ها متعلق به همان برند باشند.")
            elif invalid_master_refs:
                messages.error(request, "نوع دستگاه، برند، کیفیت یا مدل باید از داده‌های پایه فعال مرکز کنترل انتخاب شود.")
            elif PlatformCatalogItem.objects.exclude(pk=item.pk).filter(item_type=item.item_type, name=item.name, category=item.category, parent_name=item.parent_name).exists():
                messages.error(request, "این آیتم قبلاً در همین بخش ثبت شده است.")
            else:
                with transaction.atomic():
                    item.save()
                    if item.item_type == "part_category" and previous_name and previous_name != item.name:
                        PlatformCatalogItem.objects.filter(item_type="part_item", category=previous_name).update(category=item.name)
                save_item_succeeded = True
                messages.success(request, "آیتم مرکز کنترل با موفقیت ذخیره شد.")
        elif action == "toggle_item":
            item = get_object_or_404(PlatformCatalogItem, pk=request.POST.get("item_id"), item_type=item_type)
            item.is_active = not item.is_active
            item.save(update_fields=["is_active", "updated_at"])
            messages.success(request, "وضعیت آیتم تغییر کرد.")
        elif action == "delete_item":
            item = get_object_or_404(PlatformCatalogItem, pk=request.POST.get("item_id"), item_type=item_type)
            if item.item_type == "part_category" and PlatformCatalogItem.objects.filter(item_type="part_item", category=item.name).exists():
                messages.error(request, "این دسته به نوع‌های قطعه متصل است؛ ابتدا آن قطعات را ویرایش یا حذف کنید.")
            elif item.item_type == "part_item" and item.inventory_adoptions.exists():
                messages.error(request, "این قطعه مرجع در انبار کاربران استفاده شده و قابل حذف نیست؛ آن را غیرفعال کنید.")
            else:
                try:
                    item.delete()
                    messages.success(request, "آیتم کاتالوگ حذف شد.")
                except ProtectedError:
                    messages.error(request, "این آیتم در داده‌های عملیاتی استفاده شده و فقط قابل غیرفعال‌سازی است.")
        elif action == "save_tac":
            tac_id = request.POST.get("tac_id")
            raw_identifier = only_digits(request.POST.get("tac"))
            sample_imei = raw_identifier[:15] if len(raw_identifier) >= 15 else ""
            raw_tac = raw_identifier[:8]
            brand = (request.POST.get("brand") or "").strip()
            device_type = (request.POST.get("device_type") or "").strip()
            brand_item = PlatformCatalogItem.objects.filter(
                item_type="device_brand", is_active=True, name__iexact=brand
            ).first() if brand else None
            device_type_item = PlatformCatalogItem.objects.filter(
                item_type="device_type", is_active=True, name__iexact=device_type
            ).first() if device_type else None
            technical_model = (request.POST.get("technical_model") or "").strip()
            marketing_name = (request.POST.get("marketing_name") or "").strip()
            internal_note = (request.POST.get("internal_note") or "").strip()
            image_file = request.FILES.get("image")
            source = request.POST.get("source") or "manual"
            model_item = PlatformCatalogItem.objects.filter(
                item_type="device_model", is_active=True, parent=brand_item,
                category=device_type_item.name if device_type_item else ""
            ).filter(Q(name__iexact=marketing_name or technical_model) | Q(factory_model_name__iexact=technical_model)).order_by("id").first()
            if len(raw_tac) != 8 or len(raw_identifier) not in {8, 15}:
                messages.error(request, "شناسه باید TAC هشت‌رقمی یا IMEI پانزده‌رقمی باشد.")
            elif not PlatformCatalogItem.objects.filter(item_type="device_brand", is_active=True, name__iexact=brand).exists():
                messages.error(request, "برند باید از فهرست فعال مخزن مرکزی انتخاب شود.")
            elif not device_type_item:
                messages.error(request, "نوع دستگاه را از فهرست فعال مخزن مرکزی انتخاب کنید.")
            elif not (technical_model or marketing_name):
                messages.error(request, "برای TAC حداقل مدل فنی یا نام بازاری را وارد کنید.")
            else:
                if not model_item:
                    model_item = PlatformCatalogItem.objects.create(
                        item_type="device_model", name=marketing_name or technical_model,
                        parent=brand_item, parent_name=brand_item.name, category=device_type_item.name,
                        factory_model_name=technical_model, is_active=True,
                        description="ثبت دستی از بانک شناسه‌های مرکز کنترل",
                    )
                if image_file:
                    upload_error = validate_image_upload(image_file, max_bytes=3 * 1024 * 1024)
                    if upload_error:
                        messages.error(request, upload_error)
                        return redirect("saas:catalog_control_page", control_key=requested_key)
                    model_item.image_file = image_file
                    model_item.save(update_fields=["image_file", "updated_at"])
                valid_source = source if source in dict(PlatformTacIdentity.SOURCE_CHOICES) else "manual"
                tac_obj, _ = PlatformTacIdentity.objects.update_or_create(
                    tac=raw_tac,
                    defaults={"model_item": model_item, "sample_imei": sample_imei, "technical_model": technical_model, "source": valid_source, "metadata": {"note": internal_note}},
                )
                if sample_imei:
                    PlatformImeiIdentity.objects.update_or_create(
                        imei=sample_imei,
                        defaults={"tac": tac_obj, "model_item": model_item, "source": valid_source, "metadata": {"note": internal_note}},
                    )
                messages.success(request, "شناسه در بانک مرکزی ذخیره شد.")
        elif action == "approve_tac":
            identity_model = PlatformImeiIdentity if is_imei_page else PlatformTacIdentity
            tac_obj = get_object_or_404(identity_model, pk=request.POST.get("tac_id"))
            tac_obj.source = "manual"
            tac_obj.save(update_fields=["source", "last_seen_at"])
            messages.success(request, "تطبیق IMEI/TAC تأیید شد و از این پس در پذیرش استفاده می‌شود.")
        elif action == "delete_tac":
            identity_model = PlatformImeiIdentity if is_imei_page else PlatformTacIdentity
            tac_obj = get_object_or_404(identity_model, pk=request.POST.get("tac_id"))
            tac_obj.delete()
            messages.success(request, "شناسه از بانک مرکزی حذف شد.")
        if action == "save_item" and not save_item_succeeded and request.POST.get("item_id"):
            target = reverse("saas:catalog_control_page", kwargs={"control_key": requested_key})
            return redirect(f"{target}?edit={item.pk}")
        return redirect("saas:catalog_control_page", control_key=requested_key)

    q = (request.GET.get("q") or "").strip()
    brand_filter = (request.GET.get("brand") or "").strip()
    model_filter = (request.GET.get("model") or "").strip()
    device_type_filter = (request.GET.get("device_type") or "").strip()
    try:
        page_size = int(request.GET.get("page_size") or 20)
    except (TypeError, ValueError):
        page_size = 20
    if page_size not in {20, 50, 100}:
        page_size = 20
    catalog_annotations = {
        "adoption_count": Count("inventory_adoptions", filter=Q(inventory_adoptions__is_active=True), distinct=True),
        "tac_count": Count("tac_identities", distinct=True),
        "name_compact": compact_db_expression("name"),
        "category_compact": compact_db_expression("category"),
        "parent_compact": compact_db_expression("parent_name"),
    }
    # Price facts are a large table. Join them only on the model page where the
    # counters are actually rendered; brand/part/issue catalogue pages stay cheap.
    if item_type == "device_model":
        catalog_annotations.update({
            "price_observation_count": Count(
                "model_repair_observations",
                filter=Q(model_repair_observations__is_eligible=True, model_repair_observations__gross_price__gt=0),
                distinct=True,
            ),
            "price_issue_count": Count(
                "model_repair_observations__canonical_issue",
                filter=Q(model_repair_observations__is_eligible=True, model_repair_observations__gross_price__gt=0),
                distinct=True,
            ),
        })
    items_qs = PlatformCatalogItem.objects.filter(item_type=item_type).annotate(
        **catalog_annotations
    ).order_by("category", "parent_name", "sort_order", "name")
    if q:
        compact_q = compact_search_value(q)
        items_qs = items_qs.filter(
            Q(name__icontains=q) | Q(category__icontains=q) | Q(parent_name__icontains=q) | Q(code__icontains=q)
            | Q(name_compact__icontains=compact_q) | Q(category_compact__icontains=compact_q) | Q(parent_compact__icontains=compact_q)
        )
    if item_type == "device_model":
        if brand_filter:
            items_qs = items_qs.filter(parent_name=brand_filter)
        if device_type_filter:
            items_qs = items_qs.filter(category=device_type_filter)
        if model_filter:
            compact_model_filter = compact_search_value(model_filter)
            items_qs = items_qs.filter(
                Q(name__icontains=model_filter) | Q(factory_model_name__icontains=model_filter)
                | Q(name_compact__icontains=compact_model_filter)
            )
    item_total = items_qs.count()
    page_obj = Paginator(items_qs, page_size).get_page(request.GET.get("page") or 1)
    if item_type == "device_model":
        for catalog_model in page_obj.object_list:
            tac_summary = f"{catalog_model.tac_count} شناسه TAC متصل"
            catalog_model.description = f"{catalog_model.description} | {tac_summary}" if catalog_model.description else tac_summary
    tac_q = (request.GET.get("tac_q") or "").strip()
    tac_brand = (request.GET.get("tac_brand") or "").strip()
    tac_model = (request.GET.get("tac_model") or "").strip()
    if is_imei_page:
        tac_qs = PlatformImeiIdentity.objects.select_related("model_item", "tac", "last_organization").order_by("-last_seen_at")
    elif is_tac_page:
        tac_qs = PlatformTacIdentity.objects.select_related("model_item").annotate(imei_count=Count("imei_identities", distinct=True)).order_by("-last_seen_at")
    else:
        tac_qs = PlatformTacIdentity.objects.none()
    if tac_q:
        tac_digits = only_digits(tac_q)
        if is_imei_page:
            tac_qs = tac_qs.filter(Q(imei__icontains=tac_digits or tac_q) | Q(tac__tac__icontains=tac_digits or tac_q) | Q(model_item__parent_name__icontains=tac_q) | Q(model_item__name__icontains=tac_q))
        else:
            tac_qs = tac_qs.filter(Q(tac__icontains=tac_digits or tac_q) | Q(model_item__parent_name__icontains=tac_q) | Q(technical_model__icontains=tac_q) | Q(model_item__name__icontains=tac_q))
    if tac_brand:
        tac_qs = tac_qs.filter(model_item__parent_name__iexact=tac_brand)
    if tac_model:
        tac_qs = tac_qs.filter(Q(model_item__factory_model_name__icontains=tac_model) | Q(model_item__name__icontains=tac_model))
    counts = {key: PlatformCatalogItem.objects.filter(item_type=key).count() for key, _ in PlatformCatalogItem.TYPE_CHOICES}
    tac_items = list(tac_qs[:120])
    tac_model_counts = Counter()
    if is_identity_page:
        for row in PlatformTacIdentity.objects.values("model_item__parent_name", "model_item__name"):
            tac_model_counts[(compact_search_value(row["model_item__parent_name"]), compact_search_value(row["model_item__name"]))] += 1
    source_kind_map = {
        "external": "API",
        "catalog": "مخزن داخلی",
        "bundled_tac": "بانک داخلی TAC",
        "tac_cache": "کش سامانه",
        "history": "سوابق پذیرش",
        "manual": "تأیید کاربر/سوپرادمین",
        "pending_review": "انتخاب کاربر؛ در انتظار تأیید",
    }
    missing_sample_tacs = [item.tac for item in tac_items if not getattr(item, "sample_imei", "")]
    if missing_sample_tacs and is_tac_page:
        device_samples = {}
        for device in Device.objects.filter(tac__in=missing_sample_tacs).exclude(imei="").order_by("-id"):
            digits = only_digits(device.imei)
            if len(digits) >= 15 and device.tac not in device_samples:
                device_samples[device.tac] = digits[:15]
        for item in tac_items:
            if not getattr(item, "sample_imei", "") and item.tac in device_samples:
                item.sample_imei = device_samples[item.tac]
    for item in tac_items:
        model_item = item.model_item
        if is_imei_page:
            item.sample_imei = item.imei
            item.tac_value = item.tac.tac if item.tac_id else item.imei[:8]
            item.imei_display = item.imei
            item.technical_model = item.tac.technical_model if item.tac_id else model_item.factory_model_name
        else:
            item.tac_value = item.tac
            item.imei_display = item.tac
        item.brand_name = model_item.parent_name
        item.marketing_name_value = model_item.name
        item.internal_note = (item.metadata or {}).get("note", "")
        item.sort_order = 0
        item.model_source_label = source_kind_map.get(item.source, item.get_source_display())
        item.image_src = model_item.image_src
        item.model_tac_count = tac_model_counts.get(
            (compact_search_value(item.brand_name), compact_search_value(item.marketing_name_value)),
            1,
        )
    tac_family_summaries = []
    seen_tac_families = set()
    for item in tac_items:
        family_key = (compact_search_value(item.brand_name), compact_search_value(item.marketing_name_value))
        if family_key in seen_tac_families:
            continue
        seen_tac_families.add(family_key)
        tac_family_summaries.append({
            "brand": item.brand_name,
            "model": item.marketing_name_value,
            "count": item.model_tac_count,
        })
    pending_tac_count = PlatformTacIdentity.objects.filter(source="pending_review").count()
    control_sections = []
    for key, label, icon, count in [
        ("imei", "بانک IMEI", "scan-line", PlatformImeiIdentity.objects.count()),
        ("tac", "بانک TAC", "binary", PlatformTacIdentity.objects.count()),
        ("device_type", "نوع دستگاه", "monitor-smartphone", counts.get("device_type", 0)),
        ("device_brand", "برندها", "monitor-smartphone", counts.get("device_brand", 0)),
        ("device_model", "مدل‌ها", "smartphone", counts.get("device_model", 0)),
        ("part_category", "دسته قطعات", "folder-plus", counts.get("part_category", 0)),
        ("part_item", "لیست قطعات", "package-search", counts.get("part_item", 0)),
        ("part_quality", "کیفیت قطعه", "badge-check", counts.get("part_quality", 0)),
        ("part_feature", "ویژگی‌های فیزیکی", "shapes", counts.get("part_feature", 0)),
        ("device_color", "رنگ‌ها", "palette", counts.get("device_color", 0)),
        ("customer_issue", "عیوب مشتری", "list-checks", counts.get("customer_issue", 0)),
        ("accessory", "لوازم جانبی", "package-plus", counts.get("accessory", 0)),
    ]:
        control_sections.append({"key": key, "label": label, "icon": icon, "count": count, "href": reverse("saas:catalog_control_page", kwargs={"control_key": key})})
    current_type_label = "بانک IMEI" if is_imei_page else ("بانک TAC" if is_tac_page else valid_item_types.get(item_type, "مرکز کنترل"))
    category_choices = PlatformCatalogItem.objects.filter(item_type="part_category", is_active=True).order_by("sort_order", "name")
    part_quality_choices = PlatformCatalogItem.objects.filter(item_type="part_quality", is_active=True).order_by("sort_order", "name")
    physical_feature_choices = PlatformCatalogItem.objects.filter(item_type="part_feature", is_active=True).order_by("sort_order", "name")
    device_brand_choices = PlatformCatalogItem.objects.filter(item_type="device_brand", is_active=True).order_by("sort_order", "name")
    device_type_choices = PlatformCatalogItem.objects.filter(item_type="device_type", is_active=True).order_by("sort_order", "name")
    device_model_choices = PlatformCatalogItem.objects.filter(item_type="device_model", is_active=True).order_by("parent_name", "sort_order", "name")
    edit_item = None
    edit_compatible_models = set()
    edit_physical_features = set()
    edit_color_options = set()
    model_price_rows = []
    if not is_identity_page and request.GET.get("edit"):
        edit_item = get_object_or_404(PlatformCatalogItem, pk=request.GET.get("edit"), item_type=item_type)
        if edit_item.item_type == "device_model":
            typed_sibling = (
                _valid_device_model_edit_sibling(edit_item)
                if not edit_item.category or not edit_item.parent_id
                else None
            )
            if typed_sibling:
                messages.info(
                    request,
                    "این رکورد قدیمی نوع دستگاه نداشت؛ ویرایش به رکورد معتبر و همسان مخزن هدایت شد.",
                )
                target = reverse("saas:catalog_control_page", kwargs={"control_key": requested_key})
                return redirect(f"{target}?edit={typed_sibling.pk}")
            try:
                from saas.analytics.pricing import model_issue_price_statistics
                model_price_rows = model_issue_price_statistics(edit_item, recent_days=730)
            except Exception:
                logger.exception("Could not build model issue price dashboard", extra={"model_id": edit_item.pk})
                model_price_rows = []
        if edit_item.item_type in {"part_item", "part_category"}:
            edit_compatible_models = {
                value.strip()
                for value in (edit_item.compatible_models or "").replace("،", ",").split(",")
                if value.strip()
            }
            edit_physical_features = {value.strip() for value in (edit_item.physical_features or "").replace("،", ",").split(",") if value.strip()}
            edit_color_options = {value.strip() for value in (edit_item.color_options or "").replace("،", ",").split(",") if value.strip()}
    edit_tac = None
    if is_identity_page and request.GET.get("edit_tac"):
        edit_model = PlatformImeiIdentity if is_imei_page else PlatformTacIdentity
        edit_tac = get_object_or_404(edit_model.objects.select_related("model_item", "tac") if is_imei_page else edit_model.objects.select_related("model_item"), pk=request.GET.get("edit_tac"))
        edit_tac.sample_imei = edit_tac.imei if is_imei_page else edit_tac.sample_imei
        edit_tac.brand_name = edit_tac.model_item.parent_name
        edit_tac.marketing_name_value = edit_tac.model_item.name
        edit_tac.technical_model = edit_tac.tac.technical_model if is_imei_page and edit_tac.tac_id else edit_tac.technical_model
        edit_tac.device_type_value = edit_tac.model_item.category
    return render(request, "saas/catalog_controls.html", {
        "control_key": requested_key,
        "is_imei_page": is_imei_page,
        "is_tac_page": is_tac_page,
        "is_identity_page": is_identity_page,
        "item_type": item_type,
        "current_type_label": current_type_label,
        "q": q,
        "items": page_obj.object_list,
        "page_obj": page_obj,
        "page_size": page_size,
        "item_total": item_total,
        "brand_filter": brand_filter,
        "model_filter": model_filter,
        "device_type_filter": device_type_filter,
        "counts": counts,
        "type_tabs": control_sections,
        "control_sections": control_sections,
        "category_choices": category_choices,
        "part_quality_choices": part_quality_choices,
        "color_choices": PlatformCatalogItem.objects.filter(item_type="device_color", is_active=True).order_by("sort_order", "name"),
        "physical_feature_choices": physical_feature_choices,
        "edit_physical_features": edit_physical_features,
        "edit_color_options": edit_color_options,
        "device_brand_choices": device_brand_choices,
        "device_type_choices": device_type_choices,
        "device_model_choices": device_model_choices,
        "type_choices": PlatformCatalogItem.TYPE_CHOICES,
        "tac_items": tac_items,
        "tac_family_summaries": tac_family_summaries,
        "tac_q": tac_q,
        "tac_brand": tac_brand,
        "tac_model": tac_model,
        "tac_total": tac_qs.count(),
        "pending_tac_count": pending_tac_count,
        "tac_source_choices": PlatformTacIdentity.SOURCE_CHOICES,
        "edit_item": edit_item,
        "edit_compatible_models": edit_compatible_models,
        "model_price_rows": model_price_rows,
        "model_price_total_observations": sum(row.get("count", 0) for row in model_price_rows),
        "edit_tac": edit_tac,
    })


@platform_admin_required
def users(request):
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create_user":
            username = normalize_english_username(request.POST.get("username"))
            first_name = (request.POST.get("first_name") or "").strip()
            last_name = (request.POST.get("last_name") or "").strip()
            email = (request.POST.get("email") or "").strip()
            # Older inline edit forms did not always submit the login/mobile
            # field. Keep the verified current value unless the manager
            # explicitly enters a replacement.
            phone = normalize_phone(request.POST.get("phone")) or normalize_phone(
                membership.user.username
            ) or normalize_phone(getattr(getattr(membership.user, "saas_profile", None), "phone", ""))
            public_role = request.POST.get("public_role") or "individual"
            profile_status = request.POST.get("profile_status") or "active"
            business_name = (request.POST.get("business_name") or "").strip()
            province, city = canonical_iran_location(
                request.POST.get("province"), request.POST.get("city")
            )
            requested_password = request.POST.get("password") or ""
            generated_password = not bool(requested_password)
            password = requested_password or temporary_password()
            valid_statuses = {"pending", "active", "suspended"}

            if not username:
                messages.error(request, "نام کاربری انگلیسی الزامی است.")
            elif not valid_english_username(username):
                messages.error(request, "نام کاربری باید ۴ تا ۳۰ کاراکتر، با حرف انگلیسی شروع و فقط شامل حروف انگلیسی کوچک، عدد، نقطه، خط تیره یا زیرخط باشد.")
            elif User.objects.filter(username__iexact=username).exists():
                messages.error(request, "این نام کاربری قبلاً استفاده شده است.")
            elif not phone:
                messages.error(request, "شماره موبایل معتبر برای حساب کاربر الزامی است.")
            elif AccountProfile.objects.filter(phone=phone).exists():
                messages.error(request, "این شماره موبایل قبلاً به حساب دیگری متصل شده است.")
            elif public_role not in SAAS_PUBLIC_ROLE_VALUES:
                messages.error(request, "نقش انتخاب‌شده معتبر نیست.")
            elif profile_status not in valid_statuses:
                messages.error(request, "وضعیت انتخاب‌شده معتبر نیست.")
            elif public_role in SAAS_BUSINESS_ROLE_VALUES and not business_name:
                messages.error(request, "نام کسب‌وکار برای این نقش الزامی است.")
            elif not province or not city:
                messages.error(request, "استان و شهرستان را از فهرست رسمی انتخاب کنید.")
            else:
                candidate = User(username=username, first_name=first_name, last_name=last_name, email=email)
                try:
                    validate_password(password, user=candidate)
                except ValidationError as exc:
                    messages.error(request, " ".join(exc.messages))
                else:
                    profile = None
                    try:
                        with transaction.atomic():
                            candidate.set_password(password)
                            candidate.is_active = profile_status != "suspended"
                            candidate.save()
                            profile = AccountProfile.objects.create(
                                user=candidate,
                                phone=phone,
                                public_role=public_role,
                                status="pending" if profile_status == "active" else profile_status,
                                organization_name=business_name,
                                province=province,
                                city=city,
                                must_change_password=generated_password or request.POST.get("must_change_password") == "on",
                            )
                            PlatformAuditLog.objects.create(
                                actor=request.user,
                                action="staff_created",
                                target_user=candidate,
                                description=f"حساب {profile.get_public_role_display()} با نام کاربری {candidate.username} توسط مدیر سامانه ساخته شد.",
                                ip_address=client_ip(request),
                            )
                    except IntegrityError:
                        messages.error(request, "نام کاربری یا شماره موبایل قبلاً استفاده شده است.")
                    else:
                        workspace_warning = ""
                        if profile_status == "active" and profile:
                            if public_role in SAAS_BUSINESS_ROLE_VALUES:
                                try:
                                    approve_profile_on_public_schema(
                                        profile, approved_by=request.user, ip_address=client_ip(request)
                                    )
                                except Exception as exc:
                                    logger.exception("Workspace provisioning failed for superadmin-created account", extra={"user_id": candidate.pk})
                                    metadata = dict(profile.metadata or {})
                                    metadata.update({
                                        "provisioning_state": "failed",
                                        "provisioning_error": str(exc)[:1500],
                                        "provisioning_finished_at": timezone.now().isoformat(),
                                    })
                                    AccountProfile.objects.filter(pk=profile.pk).update(metadata=metadata)
                                    workspace_warning = " حساب ساخته شد اما فضای کاری کامل نشد؛ از کلید «ترمیم فضای کاری» همان ردیف استفاده کنید."
                            else:
                                activate_profile_without_blocking(profile, approved_by=request.user, ip_address=client_ip(request))
                        if generated_password:
                            messages.success(request, f"حساب ساخته شد. رمز موقت {candidate.username}: {password}.{workspace_warning}")
                        else:
                            messages.success(request, f"حساب کاربر با موفقیت ساخته شد.{workspace_warning}")
            return redirect("saas:users")

        target = get_object_or_404(User, pk=request.POST.get("user_id"))
        if action == "reset_password" and target.is_superuser:
            messages.error(request, "بازنشانی رمز سوپرادمین فقط از طریق فرمان امن روی سرور مجاز است.")
            return redirect("saas:users")
        if action == "repair_workspace":
            profile = AccountProfile.objects.filter(user=target).first()
            role_to_org_type = {
                "workshop_owner": Organization.TYPE_WORKSHOP,
                "supplier": Organization.TYPE_SUPPLIER,
                "warranty_company": Organization.TYPE_WARRANTY,
                "courier": Organization.TYPE_COURIER,
            }
            expected_type = role_to_org_type.get(getattr(profile, "public_role", ""))
            if not profile:
                messages.error(request, "این کاربر پروفایل سامانه ندارد؛ ابتدا پروفایل او را تکمیل کنید.")
            elif profile.status != "active":
                messages.error(request, "ترمیم فضای کاری فقط برای حساب حرفه‌ای فعال انجام می‌شود.")
            elif not expected_type:
                messages.error(request, "نقش این کاربر فضای کاری کسب‌وکار مستقل ندارد.")
            elif Organization.objects.filter(
                owner=target, organization_type=expected_type, status__in=["suspended", "closed"]
            ).exists():
                messages.error(request, "این حساب فضای کاری تعلیق‌شده یا بسته‌شده دارد؛ ابتدا وضعیت همان فضای کاری را بررسی کنید. ترمیم خودکار فضای جدید نمی‌سازد.")
            else:
                try:
                    # Reuse/claim a unique legacy workspace by owner/phone before
                    # creating anything new; then approve_profile completes the
                    # owner membership and tenant-side supplier/workshop mirror.
                    business_organization_for_user(
                        target, expected_type, create_if_missing=False
                    )
                    organization = approve_profile_on_public_schema(
                        profile, approved_by=request.user, ip_address=client_ip(request)
                    )
                    if not organization or organization.organization_type != expected_type:
                        raise RuntimeError("business_workspace_not_created")
                    membership = OrganizationMembership.objects.filter(
                        organization=organization, user=target, role="owner", status="active"
                    ).first()
                    if not membership:
                        raise RuntimeError("owner_membership_not_created")
                    profile.refresh_from_db(fields=["metadata", "status", "updated_at"])
                    PlatformAuditLog.objects.create(
                        actor=request.user,
                        action="workspace_repaired",
                        organization=organization,
                        target_user=target,
                        description=f"فضای کاری حساب {target.username} به‌صورت دستی بررسی و ترمیم شد.",
                        ip_address=client_ip(request),
                    )
                except Exception as exc:
                    logger.exception("Manual business workspace repair failed", extra={"user_id": target.pk})
                    metadata = dict(getattr(profile, "metadata", {}) or {})
                    metadata.update({
                        "provisioning_state": "failed",
                        "provisioning_error": str(exc)[:1500],
                        "provisioning_finished_at": timezone.now().isoformat(),
                    })
                    AccountProfile.objects.filter(pk=profile.pk).update(metadata=metadata)
                    messages.error(request, "ترمیم فضای کاری کامل نشد. علت فنی در همان ردیف کاربر ثبت شد تا قابل پیگیری باشد.")
                else:
                    messages.success(request, f"فضای کاری «{organization.name}» و دسترسی مالک با موفقیت ترمیم شد.")
            return redirect(f"{reverse('saas:users')}?q={target.username}")
        if action == "repair_login":
            profile = AccountProfile.objects.filter(user=target).first()
            if not profile:
                messages.error(request, "این حساب پروفایل SaaS ندارد؛ ابتدا پروفایل کاربر را تکمیل کنید.")
                return redirect(f"{reverse('saas:users')}?q={target.username}")

            repaired = []
            warnings = []
            canonical = canonical_iran_mobile(profile.phone or target.username)
            if re.fullmatch(r"09\d{9}", canonical or ""):
                same_phone_user_ids = []
                for candidate in AccountProfile.objects.only("user_id", "phone").iterator(chunk_size=1000):
                    if canonical_iran_mobile(candidate.phone) == canonical:
                        same_phone_user_ids.append(candidate.user_id)
                unique_phone_owner = len(set(same_phone_user_ids)) <= 1
                if unique_phone_owner:
                    if profile.phone != canonical:
                        profile.phone = canonical
                        profile.save(update_fields=["phone", "updated_at"])
                        repaired.append("شماره موبایل پروفایل استاندارد شد")
                    username_canonical = canonical_iran_mobile(target.username)
                    if username_canonical == canonical and target.username != canonical:
                        if not User.objects.filter(username=canonical).exclude(pk=target.pk).exists():
                            target.username = canonical
                            target.save(update_fields=["username"])
                            repaired.append("نام کاربری موبایلی استاندارد شد")
                else:
                    warnings.append("این شماره روی بیش از یک حساب وجود دارد؛ حساب‌های تکراری باید دستی بررسی شوند")

            if profile.status == "active" and not target.is_active:
                target.is_active = True
                target.save(update_fields=["is_active"])
                repaired.append("اجازه ورود Django با وضعیت فعال پروفایل هماهنگ شد")

            if not target.has_usable_password():
                if not profile.must_change_password:
                    profile.must_change_password = True
                    profile.save(update_fields=["must_change_password", "updated_at"])
                    repaired.append("حساب برای تعیین رمز جدید علامت‌گذاری شد")
                warnings.append("رمز مهاجرتی قابل بازیابی نیست؛ کاربر باید با OTP رمز جدید تعیین کند یا مدیر رمز را صریحاً بازنشانی کند")

            if profile.status == "active" and profile.public_role in SAAS_BUSINESS_ROLE_VALUES:
                try:
                    organization = approve_profile_on_public_schema(
                        profile, approved_by=request.user, ip_address=client_ip(request)
                    )
                except Exception as exc:
                    logger.exception("Login repair workspace provisioning failed", extra={"user_id": target.pk})
                    warnings.append(f"ترمیم فضای کاری کامل نشد: {type(exc).__name__}")
                else:
                    if organization:
                        repaired.append("فضای کاری و عضویت مالک بررسی و تکمیل شد")

            if profile.public_role == "workshop_staff" and profile.status == "active":
                has_internal_membership = OrganizationMembership.objects.filter(
                    user=target, is_internal_account=True, status="active",
                    organization__status__in=["trial", "active"],
                ).exists()
                if not has_internal_membership:
                    warnings.append("کاربر داخلی عضویت فعال تعمیرگاه ندارد؛ اتصال او باید از تعمیرگاه مربوط مشخص شود")

            PlatformAuditLog.objects.create(
                actor=request.user,
                action="login_account_repaired",
                target_user=target,
                description=" | ".join(repaired + warnings)[:2000] or "بررسی ورود انجام شد و مورد قابل ترمیم خودکار پیدا نشد.",
                ip_address=client_ip(request),
            )
            if repaired:
                messages.success(request, "ترمیم ورود انجام شد: " + "، ".join(repaired))
            if warnings:
                messages.warning(request, "نیازمند اقدام تکمیلی: " + "؛ ".join(warnings))
            if not repaired and not warnings:
                messages.info(request, "ساختار ورود این حساب سالم است و مورد قابل ترمیمی پیدا نشد.")
            return redirect(f"{reverse('saas:users')}?q={target.username}")

        if action == "update_user":
            if target.is_superuser and target.pk != request.user.pk:
                messages.error(request, "ویرایش سوپرادمین دیگر از مرکز کاربران مجاز نیست.")
                return redirect("saas:users")
            first_name = (request.POST.get("first_name") or "").strip()
            last_name = (request.POST.get("last_name") or "").strip()
            email = (request.POST.get("email") or "").strip()
            phone = normalize_phone(request.POST.get("phone")) or (request.POST.get("phone") or "").strip()
            province, city = canonical_iran_location(
                request.POST.get("province"), request.POST.get("city")
            )
            address = (request.POST.get("address") or "").strip()
            postal_code = only_digits(request.POST.get("postal_code"))
            public_role = request.POST.get("public_role") or "individual"
            profile_status = request.POST.get("profile_status") or "pending"
            is_active = request.POST.get("is_active") == "on"
            must_change_password = request.POST.get("must_change_password") == "on"
            can_view_inventory_prices = target.is_superuser and request.POST.get("can_view_private_inventory_prices") == "on"
            role_values = SAAS_PUBLIC_ROLE_VALUES
            status_values = {value for value, _label in AccountProfile.STATUS_CHOICES}
            if public_role not in role_values:
                messages.error(request, "نقش انتخاب‌شده معتبر نیست.")
            elif profile_status not in status_values:
                messages.error(request, "وضعیت انتخاب‌شده معتبر نیست.")
            elif public_role != "platform_admin" and not phone:
                messages.error(request, "شماره تماس برای حساب‌های غیرادمین الزامی است.")
            elif public_role != "platform_admin" and (not province or not city):
                messages.error(request, "استان و شهرستان را از فهرست رسمی انتخاب کنید.")
            else:
                with transaction.atomic():
                    target.first_name = first_name
                    target.last_name = last_name
                    target.email = email
                    target.is_active = is_active
                    target.save(update_fields=["first_name", "last_name", "email", "is_active"])
                    profile, _ = AccountProfile.objects.get_or_create(
                        user=target,
                        defaults={
                            "phone": phone or normalize_phone(target.username) or target.username,
                            "public_role": public_role,
                            "status": profile_status,
                        },
                    )
                    profile.phone = phone or profile.phone or target.username
                    profile.province = province
                    profile.city = city
                    profile.address = address
                    profile.postal_code = postal_code
                    profile.public_role = public_role
                    profile.status = profile_status
                    profile.must_change_password = must_change_password
                    profile.can_view_private_inventory_prices = can_view_inventory_prices
                    profile.save(update_fields=["phone", "province", "city", "address", "postal_code", "public_role", "status", "must_change_password", "can_view_private_inventory_prices", "updated_at"])
                    # هماهنگ‌سازی گروه‌های نقش عمومی بدون دست‌کاری گروه‌های داخلی عضویت تعمیرگاه.
                    public_group_names = list(ROLE_GROUP_MAP.values())
                    if public_group_names:
                        target.groups.remove(*Group.objects.filter(name__in=public_group_names))
                    if profile.status == "active":
                        group_name = ROLE_GROUP_MAP.get(public_role)
                        if group_name:
                            group, _ = Group.objects.get_or_create(name=group_name)
                            target.groups.add(group)
                    PlatformAuditLog.objects.create(
                        actor=request.user,
                        action="user_role_updated",
                        target_user=target,
                        description=f"مشخصات، نقش و وضعیت کاربر به {profile.get_public_role_display()} / {profile.get_status_display()} تغییر کرد.",
                        ip_address=client_ip(request),
                    )
                workspace_warning = ""
                if profile.status == "active" and profile.public_role in SAAS_BUSINESS_ROLE_VALUES:
                    try:
                        approve_profile_on_public_schema(
                            profile, approved_by=request.user, ip_address=client_ip(request)
                        )
                    except Exception as exc:
                        logger.exception("Workspace provisioning failed after user role update", extra={"user_id": target.pk})
                        metadata = dict(profile.metadata or {})
                        metadata.update({
                            "provisioning_state": "failed",
                            "provisioning_error": str(exc)[:1500],
                            "provisioning_finished_at": timezone.now().isoformat(),
                        })
                        AccountProfile.objects.filter(pk=profile.pk).update(metadata=metadata)
                        workspace_warning = " فضای کاری کامل نشد و ردیف کاربر برای ترمیم علامت‌گذاری شد."
                messages.success(request, f"مشخصات و نقش کاربر ذخیره شد.{workspace_warning}")
        elif action == "update_membership":
            membership = get_object_or_404(OrganizationMembership.objects.select_related("user", "organization"), pk=request.POST.get("membership_id"), user=target)
            role_value = request.POST.get("membership_role") or membership.role
            status_value = request.POST.get("membership_status") or membership.status
            role_values = {value for value, _label in OrganizationMembership.ROLE_CHOICES}
            status_values = {value for value, _label in OrganizationMembership.STATUS_CHOICES}
            if target.is_superuser and target.pk != request.user.pk:
                messages.error(request, "ویرایش عضویت سوپرادمین دیگر مجاز نیست.")
            elif role_value not in role_values or status_value not in status_values:
                messages.error(request, "نقش یا وضعیت عضویت معتبر نیست.")
            else:
                membership.role = role_value
                membership.status = status_value
                membership.save(update_fields=["role", "status", "updated_at"])
                sync_membership_group(membership)
                PlatformAuditLog.objects.create(
                    actor=request.user,
                    action="membership_role_updated",
                    organization=membership.organization,
                    target_user=target,
                    description=f"عضویت کاربر در {membership.organization.name} به {membership.get_role_display()} / {membership.get_status_display()} تغییر کرد.",
                    ip_address=client_ip(request),
                )
                messages.success(request, "دسترسی فضای کاری کاربر ذخیره شد.")
        elif action == "assign_module":
            organization = get_object_or_404(Organization, pk=request.POST.get("organization_id"))
            module = get_object_or_404(ProductModule, pk=request.POST.get("module_id"), is_active=True)
            user_belongs_to_organization = (
                OrganizationMembership.objects.filter(organization=organization, user=target).exists()
                or organization.owner_id == target.id
                or target.is_superuser
            )
            if not user_belongs_to_organization:
                messages.error(request, "این کاربر عضو فضای کاری انتخاب‌شده نیست؛ ابتدا دسترسی فضای کاری را اصلاح کنید.")
            else:
                OrganizationModuleSubscription.objects.update_or_create(
                    organization=organization,
                    module=module,
                    defaults={"status": "active", "starts_at": timezone.now(), "ends_at": None, "amount_toman": Decimal("0"), "purchased_by": request.user, "note": f"فعال‌سازی دستی برای کاربر {target.username} توسط سوپرادمین"},
                )
                PlatformAuditLog.objects.create(actor=request.user, action="module_purchased", organization=organization, target_user=target, description=f"ماژول {module.name} به‌صورت دستی برای حساب کسب‌وکار/کاربر فعال شد.", ip_address=client_ip(request))
                messages.success(request, f"ماژول {module.name} برای {organization.name} فعال شد.")
        elif action == "reset_password":
            requested_password = request.POST.get("new_password") or ""
            generated = not bool(requested_password)
            new_password = requested_password or temporary_password()
            try:
                validate_password(new_password, user=target)
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
            else:
                target.set_password(new_password)
                target.save(update_fields=["password"])
                try:
                    profile = target.saas_profile
                except AccountProfile.DoesNotExist:
                    has_membership = target.organization_memberships.exists()
                    profile = AccountProfile.objects.create(
                        user=target,
                        phone=normalize_phone(target.username) or target.username,
                        public_role="workshop_staff" if has_membership else "individual",
                        status="active",
                    )
                profile.must_change_password = True
                profile.save(update_fields=["must_change_password", "updated_at"])
                PlatformAuditLog.objects.create(
                    actor=request.user,
                    action="password_reset",
                    target_user=target,
                    description="رمز عبور توسط مدیر پلتفرم بازنشانی و تغییر اجباری فعال شد.",
                    ip_address=client_ip(request),
                )
                if generated:
                    messages.success(request, f"رمز موقت کاربر {target.username}: {new_password}")
                else:
                    messages.success(request, "رمز عبور بازنشانی شد و کاربر باید در ورود بعدی آن را تغییر دهد.")
        return redirect("saas:users")

    q = (request.GET.get("q") or "").strip()
    role = (request.GET.get("role") or "").strip()
    status = (request.GET.get("status") or "").strip()
    # Platform administrators are security principals, not customer/user accounts.
    # Keep them completely outside the ordinary account catalogue and its metrics;
    # otherwise a CLI-created superuser appears as an incomplete SaaS profile.
    base_qs = (
        User.objects.filter(is_superuser=False)
        .select_related("saas_profile")
        .prefetch_related("organization_memberships__organization")
    )
    qs = base_qs.order_by("-date_joined")
    if q:
        qs = qs.filter(
            Q(username__icontains=q)
            | Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(email__icontains=q)
            | Q(saas_profile__phone__icontains=q)
            | Q(saas_profile__organization_name__icontains=q)
            | Q(organization_memberships__organization__name__icontains=q)
        ).distinct()
    if role:
        qs = qs.filter(saas_profile__public_role=role)
    if status:
        qs = qs.filter(saas_profile__status=status)
    page_obj = Paginator(qs, 50).get_page(request.GET.get("page") or 1)
    provinces, city_map = province_city_context()
    users_list = list(page_obj.object_list)
    business_role_types = {
        "workshop_owner": Organization.TYPE_WORKSHOP,
        "supplier": Organization.TYPE_SUPPLIER,
        "warranty_company": Organization.TYPE_WARRANTY,
        "courier": Organization.TYPE_COURIER,
    }
    page_user_ids = [item.id for item in users_list]
    owned_businesses = {}
    if page_user_ids:
        for organization in Organization.objects.filter(
            owner_id__in=page_user_ids,
            organization_type__in=set(business_role_types.values()),
        ).order_by("-updated_at", "-id"):
            owned_businesses.setdefault((organization.owner_id, organization.organization_type), organization)
    workspace_repair_count = 0
    for item in users_list:
        try:
            item.profile_safe = item.saas_profile
        except AccountProfile.DoesNotExist:
            item.profile_safe = None
        item.location_province, item.location_city = canonical_iran_location(
            getattr(item.profile_safe, "province", ""),
            getattr(item.profile_safe, "city", ""),
        )
        item.saas_avatar = user_avatar_meta(item)
        item.active_memberships = [
            membership for membership in item.organization_memberships.all()
            if membership.status == "active"
            and (membership.role != "owner" or not membership.organization.owner_id or membership.organization.owner_id == item.id)
        ]
        item.business_workspace = None
        item.workspace_needs_repair = False
        item.workspace_blocked = False
        item.provisioning_state = ""
        item.provisioning_error = ""
        expected_type = business_role_types.get(getattr(item.profile_safe, "public_role", ""))
        if item.profile_safe and expected_type:
            metadata = dict(item.profile_safe.metadata or {})
            item.provisioning_state = str(metadata.get("provisioning_state") or "ready")
            item.provisioning_error = str(metadata.get("provisioning_error") or "")[:500]
            item.business_workspace = owned_businesses.get((item.id, expected_type))
            owner_membership = next((
                membership for membership in item.active_memberships
                if membership.role == "owner"
                and membership.organization.organization_type == expected_type
                and membership.organization.status in {"pending", "trial", "active"}
            ), None)
            if not item.business_workspace and owner_membership:
                item.business_workspace = owner_membership.organization
            item.workspace_blocked = bool(
                item.business_workspace
                and item.business_workspace.status in {"suspended", "closed"}
            )
            if item.profile_safe.status == "active" and not item.workspace_blocked:
                item.workspace_needs_repair = bool(
                    item.business_workspace is None
                    or owner_membership is None
                    or item.provisioning_state != "ready"
                )
            if item.workspace_needs_repair:
                workspace_repair_count += 1

    canonical_phone_users = {}
    for profile_row in AccountProfile.objects.only("user_id", "phone").iterator(chunk_size=1000):
        canonical_phone = canonical_iran_mobile(profile_row.phone)
        if re.fullmatch(r"09\d{9}", canonical_phone or ""):
            canonical_phone_users.setdefault(canonical_phone, set()).add(profile_row.user_id)
    login_issue_count = 0
    for item in users_list:
        profile = item.profile_safe
        item.login_password_usable = item.has_usable_password()
        item.login_auth_mismatch = bool(profile and profile.status == "active" and not item.is_active)
        item.login_canonical_phone = canonical_iran_mobile(getattr(profile, "phone", "") or item.username)
        item.login_phone_legacy = bool(
            profile
            and re.fullmatch(r"09\d{9}", item.login_canonical_phone or "")
            and profile.phone != item.login_canonical_phone
        )
        item.login_phone_duplicate = bool(
            item.login_canonical_phone
            and len(canonical_phone_users.get(item.login_canonical_phone, set())) > 1
        )
        item.login_needs_repair = bool(
            not item.login_password_usable
            or item.login_auth_mismatch
            or item.login_phone_legacy
            or item.login_phone_duplicate
            or item.workspace_needs_repair
        )
        if item.login_needs_repair:
            login_issue_count += 1
    context = {
        "users": users_list,
        "page_obj": page_obj,
        "q": q,
        "role": role,
        "status": status,
        "role_choices": SAAS_PUBLIC_ROLE_CHOICES,
        "create_status_choices": [("active", "فعال"), ("pending", "در انتظار بررسی"), ("suspended", "تعلیق‌شده")],
        "status_choices": AccountProfile.STATUS_CHOICES,
        "membership_role_choices": OrganizationMembership.ROLE_CHOICES,
        "membership_status_choices": OrganizationMembership.STATUS_CHOICES,
        "user_count": base_qs.count(),
        "active_user_count": base_qs.filter(saas_profile__status="active").count(),
        "professional_user_count": base_qs.exclude(saas_profile__public_role__in=["individual", "workshop_staff", "platform_admin"]).count(),
        "forced_password_count": base_qs.filter(saas_profile__must_change_password=True).count(),
        "unusable_password_count": base_qs.filter(password__startswith="!").count(),
        "login_issue_count": login_issue_count,
        "workspace_repair_count": workspace_repair_count,
        "product_modules": ProductModule.objects.filter(is_active=True).order_by("category", "sort_order", "name"),
        "organizations": Organization.objects.filter(status__in=["active", "trial", "pending"]).order_by("name"),
        "provinces": provinces,
        "city_map_json": json.dumps(city_map, ensure_ascii=False),
        "role_tabs": [
            ("workshop_owner", "تعمیرگاه‌ها"),
            ("courier", "پیک‌ها"),
            ("warranty_company", "شرکت‌های گارانتی‌کننده"),
            ("individual", "کاربران عادی"),
            ("supplier", "تأمین‌کنندگان"),
        ],
    }
    return render(request, "saas/users.html", context)



def _organization_profile_name(organization, schema_names):
    ordered_schemas = [organization.schema_name, *schema_names]
    for schema_name in dict.fromkeys(name for name in ordered_schemas if name):
        try:
            context = nullcontext()
            if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.vendor == "postgresql":
                from django_tenants.utils import schema_context
                context = schema_context(schema_name)
            with context:
                workshop = WorkshopProfile.all_objects.filter(organization=organization).first()
                if workshop:
                    name = (workshop.brand_name or workshop.name or "").strip()
                    if name:
                        return name
        except Exception:
            continue
    return organization.name


def _organization_operational_snapshot(organization):
    if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.vendor == "postgresql":
        default_schema = (
            Organization.objects.filter(is_default=True)
            .exclude(schema_name="")
            .order_by("id")
            .values_list("schema_name", flat=True)
            .first()
        )
        schema_names = list(dict.fromkeys(
            name for name in [default_schema, organization.schema_name] if name
        ))
    else:
        schema_names = [""]

    candidates = []
    errors = []
    for schema_name in schema_names:
        try:
            context = nullcontext()
            if schema_name:
                from django_tenants.utils import schema_context
                context = schema_context(schema_name)
            with context:
                from customers.models import Customer
                from billing.models import Invoice, FinancialTransaction
                today_start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
                repair_scope = Repair.all_objects.filter(organization=organization)
                daily_qs = repair_scope.filter(created_at__gte=today_start).select_related(
                    "device", "device__customer"
                ).order_by("-created_at", "-id")
                stats = {
                    "repairs": repair_scope.count(),
                    "open_repairs": repair_scope.exclude(status__in=["delivered", "returned"]).count(),
                    "daily_repairs": daily_qs.count(),
                    "customers": Customer.all_objects.filter(organization=organization).count(),
                    "invoices": Invoice.all_objects.filter(organization=organization).count(),
                    "financial_transactions": FinancialTransaction.all_objects.filter(organization=organization).count(),
                }
                daily_admissions = [
                    {
                        "id": row.id,
                        "code": row.code,
                        "customer": row.device.customer.name,
                        "device": " ".join(value for value in [row.device.brand, row.device.marketing_name or row.device.model] if value),
                        "status": row.get_status_display(),
                        "created_at": row.created_at,
                    }
                    for row in daily_qs[:10]
                ]
                candidates.append((schema_name, stats, daily_admissions))
        except Exception as exc:
            errors.append(f"{schema_name or 'default'}: {str(exc)[:180]}")

    empty = {"repairs": 0, "open_repairs": 0, "daily_repairs": 0, "customers": 0, "invoices": 0, "financial_transactions": 0}
    selected_schema, stats, daily_admissions = max(
        candidates,
        key=lambda row: (
            row[1]["repairs"],
            row[1]["customers"],
            row[1]["invoices"],
            row[1]["financial_transactions"],
        ),
        default=("", empty, []),
    )
    return {
        "stats": stats,
        "stats_error": " | ".join(errors),
        "data_schema": selected_schema or "default",
        "display_name": _organization_profile_name(organization, schema_names),
        "daily_admissions": daily_admissions,
    }


@platform_admin_required
@sensitive_post_parameters("new_password", "confirm_password")
def user_detail(request, user_id):
    ensure_default_modules()
    all_modules = list(ProductModule.objects.filter(is_active=True).order_by("category", "sort_order", "name"))
    target = get_object_or_404(User.objects.select_related("saas_profile"), pk=user_id)
    profile = getattr(target, "saas_profile", None)
    memberships = list(
        OrganizationMembership.objects.filter(user=target, status="active")
        .select_related("organization")
        .order_by("-is_primary", "organization__name")
    )
    editable_organizations = list({membership.organization_id: membership.organization for membership in memberships}.values())
    for owned in Organization.objects.filter(owner=target).exclude(pk__in=[row.pk for row in editable_organizations]):
        editable_organizations.append(owned)

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        audit_description = ""
        audit_organization = None
        try:
            if action == "update_identity":
                if profile is None:
                    profile = AccountProfile.objects.create(user=target, phone="", status="active")
                username = (request.POST.get("username") or "").strip()
                if len(username) < 3:
                    raise ValidationError("نام کاربری باید حداقل ۳ نویسه باشد.")
                if User.objects.exclude(pk=target.pk).filter(username__iexact=username).exists():
                    raise ValidationError("این نام کاربری قبلاً استفاده شده است.")
                phone = normalize_phone(request.POST.get("phone") or "")
                if request.POST.get("phone") and not re.fullmatch(r"09\d{9}", phone or ""):
                    raise ValidationError("شماره موبایل باید ۱۱ رقم و با 09 شروع شود.")
                if phone and AccountProfile.objects.exclude(pk=profile.pk).filter(phone=phone).exists():
                    raise ValidationError("این شماره موبایل به حساب دیگری متصل است؛ ابتدا ادغام حساب انجام شود.")
                national_code = only_digits(request.POST.get("national_code") or "")
                if national_code and len(national_code) != 10:
                    raise ValidationError("کد ملی باید دقیقاً ۱۰ رقم باشد.")
                latitude = longitude = None
                latitude_raw = normalize_digits(request.POST.get("latitude") or "").strip()
                longitude_raw = normalize_digits(request.POST.get("longitude") or "").strip()
                if latitude_raw or longitude_raw:
                    try:
                        latitude, longitude = Decimal(latitude_raw), Decimal(longitude_raw)
                        if not (Decimal("24") <= latitude <= Decimal("40") and Decimal("43") <= longitude <= Decimal("64")):
                            raise InvalidOperation
                    except (InvalidOperation, ValueError):
                        raise ValidationError("مختصات انتخاب‌شده خارج از محدوده معتبر ایران است.")
                role_values = {value for value, _label in AccountProfile.ROLE_CHOICES}
                status_values = {value for value, _label in AccountProfile.STATUS_CHOICES}
                public_role = request.POST.get("public_role") or profile.public_role
                profile_status = request.POST.get("profile_status") or profile.status
                if public_role not in role_values or profile_status not in status_values:
                    raise ValidationError("نقش یا وضعیت انتخاب‌شده معتبر نیست.")
                province, city = canonical_iran_location(
                    request.POST.get("province"), request.POST.get("city")
                )
                if not province or not city:
                    raise ValidationError("استان و شهرستان معتبر را از فهرست رسمی انتخاب کنید.")
                image = request.FILES.get("profile_image")
                if image:
                    image_error = validate_image_upload(image)
                    if image_error:
                        raise ValidationError(image_error)
                with transaction.atomic():
                    target.username = username
                    target.first_name = (request.POST.get("first_name") or "").strip()[:150]
                    target.last_name = (request.POST.get("last_name") or "").strip()[:150]
                    target.email = (request.POST.get("email") or "").strip()[:254]
                    target.is_active = request.POST.get("is_active") == "on"
                    target.save(update_fields=["username", "first_name", "last_name", "email", "is_active"])
                    profile.phone = phone
                    profile.national_code = national_code
                    profile.public_role = public_role
                    profile.status = profile_status
                    profile.province = province
                    profile.city = city
                    profile.address = (request.POST.get("address") or "").strip()
                    profile.postal_code = only_digits(request.POST.get("postal_code") or "")[:20]
                    profile.latitude = latitude
                    profile.longitude = longitude
                    if image:
                        profile.profile_image = image
                        profile.profile_image_status = "approved"
                        profile.profile_image_submitted_at = timezone.now()
                        profile.profile_image_reviewed_at = timezone.now()
                        profile.profile_image_reviewed_by = request.user
                    profile.save()
                audit_description = f"اطلاعات هویتی و پروفایل کاربر {target.username} ویرایش شد."
                messages.success(request, "اطلاعات کاربر و موقعیت مکانی ذخیره شد.")

            elif action == "reset_password":
                new_password = request.POST.get("new_password") or ""
                confirm_password = request.POST.get("confirm_password") or ""
                if new_password != confirm_password:
                    raise ValidationError("رمز جدید و تکرار آن یکسان نیست.")
                validate_password(new_password, user=target)
                target.set_password(new_password)
                target.save(update_fields=["password"])
                if profile:
                    profile.must_change_password = request.POST.get("must_change_password") == "on"
                    profile.password_changed_at = timezone.now()
                    profile.save(update_fields=["must_change_password", "password_changed_at", "updated_at"])
                audit_description = f"رمز عبور کاربر {target.username} توسط سوپرادمین بازنشانی شد."
                messages.success(request, "رمز عبور بازنشانی شد و همه نشست‌های قبلی کاربر نامعتبر شدند.")

            elif action == "send_manual_sms":
                recipient = normalize_phone(getattr(profile, "phone", "") or "")
                body = (request.POST.get("message") or "").strip()
                request_token = (request.POST.get("request_token") or "").strip()
                if not re.fullmatch(r"09\d{9}", recipient or ""):
                    raise ValidationError("برای این حساب شماره همراه معتبر ثبت نشده است؛ ابتدا شماره پروفایل را اصلاح کنید.")
                if not body or len(body) > 1000:
                    raise ValidationError("متن پیامک باید بین ۱ تا ۱۰۰۰ نویسه باشد.")
                if request.POST.get("confirm_send") != "on":
                    raise ValidationError("برای ارسال پیامک، تأیید نهایی را فعال کنید.")
                if not re.fullmatch(r"[A-Za-z0-9_-]{20,80}", request_token):
                    raise ValidationError("شناسه ارسال معتبر نیست؛ صفحه را تازه کنید و دوباره تلاش کنید.")
                provider = SmsProviderSetting.current()
                if not provider or provider.provider in {"manual", "mock"}:
                    raise ValidationError("سرویس پیامک واقعی در تنظیمات مرکزی فعال نیست؛ پیام ارسال نشد.")
                with transaction.atomic():
                    User.objects.select_for_update().get(pk=target.pk)
                    previous_attempt = PlatformAuditLog.objects.filter(
                        action="manual_sms_sent",
                        target_user=target,
                        metadata__request_token=request_token,
                    ).first()
                    if previous_attempt:
                        messages.warning(request, "این درخواست قبلاً ثبت شده و برای جلوگیری از ارسال تکراری دوباره ارسال نشد.")
                        return redirect("saas:user_detail", user_id=target.pk)
                    sms_audit = PlatformAuditLog.objects.create(
                        actor=request.user,
                        action="manual_sms_sent",
                        target_user=target,
                        description=f"ارسال پیامک دستی به کاربر {target.username}؛ مقصد با چهار رقم پایانی {recipient[-4:]}",
                        ip_address=client_ip(request),
                        metadata={
                            "request_token": request_token,
                            "delivery_status": "sending",
                            "phone_last4": recipient[-4:],
                            "message_length": len(body),
                            "message_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
                            "provider": provider.provider,
                        },
                    )
                try:
                    result = send_sms(
                        provider, recipient, body, refresh_balance=False,
                        organization=None, charge_wallet=False,
                    )
                    delivery_status = "submitted" if result.success else "failed"
                    provider_id = (getattr(result, "message_id", "") or "")[:120]
                    provider_error = (getattr(result, "error", "") or "")[:300]
                except Exception as exc:
                    # A transport exception can mean the provider accepted the
                    # SMS but its response was lost; never retry the same token.
                    delivery_status = "unknown"
                    provider_id = ""
                    provider_error = f"پاسخ سرویس نامشخص ({type(exc).__name__})"
                sms_audit.metadata = {
                    **(sms_audit.metadata or {}),
                    "delivery_status": delivery_status,
                    "provider_message_id": provider_id,
                    "provider_error": provider_error,
                }
                sms_audit.save(update_fields=["metadata"])
                if delivery_status == "submitted":
                    messages.success(request, "درخواست پیامک به سرویس پیامک تحویل شد؛ رسید تحویل نهایی ممکن است با تأخیر ثبت شود.")
                elif delivery_status == "unknown":
                    messages.warning(request, "پاسخ سرویس پیامک نامشخص است؛ پیش از ارسال مجدد، گزارش ارسال را بررسی کنید.")
                else:
                    messages.error(request, provider_error or "سرویس پیامک ارسال را نپذیرفت.")
                return redirect("saas:user_detail", user_id=target.pk)

            else:
                organization_id = request.POST.get("organization_id")
                allowed_ids = {row.pk for row in editable_organizations}
                try:
                    organization_id = int(organization_id)
                except (TypeError, ValueError):
                    organization_id = 0
                if organization_id not in allowed_ids:
                    raise ValidationError("فضای کاری انتخاب‌شده متعلق به این کاربر نیست.")
                audit_organization = get_object_or_404(Organization, pk=organization_id)

                if action == "update_workspace":
                    org_type_values = {value for value, _label in Organization.TYPE_CHOICES}
                    org_status_values = {value for value, _label in Organization.STATUS_CHOICES}
                    org_type = request.POST.get("organization_type") or audit_organization.organization_type
                    org_status = request.POST.get("organization_status") or audit_organization.status
                    if org_type not in org_type_values or org_status not in org_status_values:
                        raise ValidationError("نوع یا وضعیت پنل معتبر نیست.")
                    organization_province, organization_city = canonical_iran_location(
                        request.POST.get("organization_province"),
                        request.POST.get("organization_city"),
                    )
                    if not organization_province or not organization_city:
                        raise ValidationError("استان و شهرستان تعمیرگاه را از فهرست رسمی انتخاب کنید.")
                    latitude = longitude = None
                    latitude_raw = normalize_digits(request.POST.get("org_latitude") or "").strip()
                    longitude_raw = normalize_digits(request.POST.get("org_longitude") or "").strip()
                    if latitude_raw or longitude_raw:
                        try:
                            latitude, longitude = Decimal(latitude_raw), Decimal(longitude_raw)
                            if not (Decimal("24") <= latitude <= Decimal("40") and Decimal("43") <= longitude <= Decimal("64")):
                                raise InvalidOperation
                        except (InvalidOperation, ValueError):
                            raise ValidationError("مختصات تعمیرگاه معتبر نیست.")
                    audit_organization.name = (request.POST.get("organization_name") or "").strip()[:180] or audit_organization.name
                    audit_organization.organization_type = org_type
                    audit_organization.status = org_status
                    audit_organization.phone = normalize_phone(request.POST.get("organization_phone") or "")[:20]
                    audit_organization.email = (request.POST.get("organization_email") or "").strip()[:254]
                    audit_organization.province = organization_province
                    audit_organization.city = organization_city
                    audit_organization.address = (request.POST.get("organization_address") or "").strip()
                    audit_organization.postal_code = only_digits(request.POST.get("organization_postal_code") or "")[:20]
                    audit_organization.latitude = latitude
                    audit_organization.longitude = longitude
                    audit_organization.save()
                    with _schema_context_for(operational_schema_for_organization(audit_organization)):
                        workshop = WorkshopProfile.for_organization(audit_organization)
                        workshop.name = audit_organization.name
                        workshop.brand_name = audit_organization.name
                        workshop.mobile = audit_organization.phone
                        workshop.phone = audit_organization.phone
                        workshop.email = audit_organization.email
                        workshop.province = audit_organization.province
                        workshop.city = audit_organization.city
                        workshop.address = audit_organization.address
                        workshop.postal_code = audit_organization.postal_code
                        workshop.map_lat = audit_organization.latitude
                        workshop.map_lng = audit_organization.longitude
                        workshop.save()
                    audit_description = f"مشخصات فضای کاری {audit_organization.name} ویرایش شد."
                    messages.success(request, "مشخصات پنل و پروفایل تعمیرگاه هماهنگ و ذخیره شد.")

                elif action == "update_panel":
                    plan = get_object_or_404(SubscriptionPlan, pk=request.POST.get("plan_id"), is_active=True)
                    ends_at = parse_jalali_datetime(request.POST.get("panel_ends_at"), "23:59")
                    if not ends_at:
                        raise ValidationError("تاریخ پایان پنل را وارد کنید.")
                    with transaction.atomic():
                        current = Subscription.objects.select_for_update().filter(
                            organization=audit_organization,
                            status__in=["trial", "active"],
                        ).order_by("-ends_at", "-id").first()
                        if current:
                            current.plan = plan
                            current.status = "active"
                            current.ends_at = ends_at
                            current.note = "ویرایش دستی از پرونده کامل کاربر"
                            current.save(update_fields=["plan", "status", "ends_at", "note", "updated_at"])
                        else:
                            Subscription.objects.create(
                                organization=audit_organization,
                                plan=plan,
                                status="active",
                                starts_at=timezone.now(),
                                ends_at=ends_at,
                                amount_toman=0,
                                note="فعال‌سازی دستی از پرونده کامل کاربر",
                            )
                    audit_description = f"پلن {audit_organization.name} به {plan.name} تا {request.POST.get('panel_ends_at')} تغییر کرد."
                    messages.success(request, "نوع پلن و تاریخ اعتبار پنل به‌روزرسانی شد.")

                elif action in {"add_module", "add_modules"}:
                    module_ids = request.POST.getlist("module_ids")
                    if not module_ids and request.POST.get("module_id"):
                        module_ids = [request.POST.get("module_id")]
                    module_ids = [int(value) for value in module_ids if str(value).isdigit()]
                    selected_modules = [module for module in all_modules if module.id in module_ids]
                    if not selected_modules:
                        raise ValidationError("حداقل یک ماژول را برای افزودن یا تمدید انتخاب کنید.")
                    ends_raw = (request.POST.get("module_ends_at") or "").strip()
                    ends_at = parse_jalali_datetime(ends_raw, "23:59") if ends_raw else None
                    with transaction.atomic():
                        for module in selected_modules:
                            OrganizationModuleSubscription.objects.update_or_create(
                                organization=audit_organization,
                                module=module,
                                defaults={
                                    "status": "active",
                                    "starts_at": timezone.now(),
                                    "ends_at": ends_at,
                                    "amount_toman": 0,
                                    "purchased_by": request.user,
                                    "note": "فعال‌سازی یا تمدید دستی از پرونده کامل کاربر",
                                },
                            )
                    module_names = "، ".join(module.name for module in selected_modules)
                    audit_description = f"ماژول‌های {module_names} برای {audit_organization.name} دستی فعال یا تمدید شد."
                    messages.success(request, f"{len(selected_modules)} ماژول فعال یا تمدید شد.")

                elif action == "adjust_sms_credit":
                    amount_text = normalize_digits(request.POST.get("sms_adjustment") or "").replace(",", "").strip()
                    try:
                        adjustment = Decimal(amount_text)
                    except (InvalidOperation, ValueError):
                        raise ValidationError("مبلغ تغییر شارژ پیامک معتبر نیست.")
                    if adjustment == 0 or adjustment.copy_abs() > Decimal("20000000"):
                        raise ValidationError("مبلغ تغییر باید غیرصفر و حداکثر ۲۰ میلیون تومان باشد.")
                    with transaction.atomic():
                        locked = Organization.objects.select_for_update().get(pk=audit_organization.pk)
                        new_balance = Decimal(locked.sms_credit_balance_toman or 0) + adjustment
                        if new_balance < 0:
                            raise ValidationError("موجودی پیامک نمی‌تواند منفی شود.")
                        locked.sms_credit_balance_toman = new_balance
                        locked.save(update_fields=["sms_credit_balance_toman", "updated_at"])
                        audit_organization.sms_credit_balance_toman = new_balance
                    audit_description = f"شارژ پیامک {audit_organization.name} به میزان {adjustment} تومان تغییر کرد."
                    messages.success(request, f"موجودی جدید پیامک: {new_balance:,.0f} تومان")

                elif action == "update_auction_access":
                    if profile is None:
                        raise ValidationError("پروفایل حساب برای این کاربر ثبت نشده است.")
                    metadata = dict(profile.metadata or {})
                    metadata["auction_access_enabled"] = request.POST.get("auction_access_enabled") == "on"
                    profile.metadata = metadata
                    profile.save(update_fields=["metadata", "updated_at"])
                    audit_description = f"دسترسی مزایده کاربر {target.username} تغییر کرد."
                    messages.success(request, "دسترسی شرکت در مزایده ذخیره شد.")
                else:
                    raise ValidationError("عملیات درخواستی شناخته‌شده نیست.")

            if audit_description:
                PlatformAuditLog.objects.create(
                    actor=request.user,
                    action="password_reset" if action == "reset_password" else "platform_settings_updated",
                    organization=audit_organization,
                    target_user=target,
                    description=audit_description,
                    ip_address=client_ip(request),
                )
            return redirect("saas:user_detail", user_id=target.pk)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        except (IntegrityError, ValueError) as exc:
            messages.error(request, f"اطلاعات ذخیره نشد: {str(exc)[:180]}")

        return redirect("saas:user_detail", user_id=target.pk)

    organization_rows = []
    for membership in memberships:
        organization = membership.organization
        if membership.role == "owner" and organization.owner_id and organization.owner_id != target.id:
            continue
        subscription = active_subscription_for(organization)
        module_subscriptions = list(
            OrganizationModuleSubscription.objects.filter(organization=organization, status="active", module__is_active=True)
            .select_related("module")
            .order_by("module__sort_order", "module__name")
        )
        active_module_codes = active_module_codes_for(organization)
        directly_subscribed_codes = {row.module.code for row in module_subscriptions}
        module_options = [
            {
                "module": module,
                "has_access": module.code in active_module_codes,
                "can_select": module.code not in active_module_codes or module.code in directly_subscribed_codes,
                "is_renewal": module.code in directly_subscribed_codes,
            }
            for module in all_modules
        ]
        operational = _organization_operational_snapshot(organization)
        organization_rows.append({
            "membership": membership,
            "organization": organization,
            "display_name": operational["display_name"],
            "subscription": subscription,
            "module_names": [row.module.name for row in module_subscriptions],
            "module_subscriptions": module_subscriptions,
            "module_options": module_options,
            "stats": operational["stats"],
            "daily_admissions": operational["daily_admissions"],
            "stats_error": operational["stats_error"],
            "data_schema": operational["data_schema"],
        })
    tickets = SupportTicket.objects.filter(created_by=target).select_related("organization").order_by("-last_message_at")[:20]
    audit_logs = PlatformAuditLog.objects.filter(Q(target_user=target) | Q(actor=target)).select_related("organization", "actor").order_by("-created_at")[:30]
    purchase_invoices = SaasPurchaseInvoice.objects.filter(Q(purchased_by=target) | Q(organization__owner=target)).select_related("organization", "module", "plan").order_by("-created_at")[:20]
    account_totals = {
        key: sum(row["stats"][key] for row in organization_rows)
        for key in ("repairs", "open_repairs", "daily_repairs", "customers", "invoices", "financial_transactions")
    }
    provinces, city_map = province_city_context()
    profile_province, profile_city = canonical_iran_location(
        getattr(profile, "province", ""), getattr(profile, "city", "")
    )
    for row in organization_rows:
        location_province, location_city = canonical_iran_location(
            row["organization"].province, row["organization"].city
        )
        row["location_province"] = location_province
        row["location_city"] = location_city
        row["location_cities"] = city_map.get(location_province, [])
    return render(request, "saas/user_detail.html", {
        "target": target,
        "profile": profile,
        "organization_rows": organization_rows,
        "tickets": tickets,
        "audit_logs": audit_logs,
        "purchase_invoices": purchase_invoices,
        "groups": target.groups.order_by("name"),
        "provisioning_state": provisioning_state(profile) if profile else "-",
        "account_totals": account_totals,
        "editable_organizations": editable_organizations,
        "available_plans": SubscriptionPlan.objects.filter(is_active=True).order_by("sort_order", "price_toman"),
        "profile_role_choices": AccountProfile.ROLE_CHOICES,
        "profile_status_choices": AccountProfile.STATUS_CHOICES,
        "organization_type_choices": Organization.TYPE_CHOICES,
        "organization_status_choices": Organization.STATUS_CHOICES,
        "provinces": provinces,
        "city_map": city_map,
        "city_map_json": json.dumps(city_map, ensure_ascii=False),
        "profile_province": profile_province,
        "profile_city": profile_city,
        "profile_cities": city_map.get(profile_province, []),
        "auction_access_enabled": bool(profile and (profile.metadata or {}).get("auction_access_enabled", True)),
        "manual_sms_request_token": secrets.token_urlsafe(24),
    })


def change_password(request):
    if not request.user.is_authenticated:
        return redirect(f"/login/?next={request.path}")
    profile = getattr(request.user, "saas_profile", None)
    errors = {}
    if request.method == "POST":
        current_password = request.POST.get("current_password") or ""
        new_password = request.POST.get("new_password") or ""
        confirm_password = request.POST.get("confirm_password") or ""
        if not request.user.check_password(current_password):
            errors["current_password"] = "رمز عبور فعلی صحیح نیست."
        if new_password != confirm_password:
            errors["confirm_password"] = "رمز جدید و تکرار آن یکسان نیست."
        try:
            validate_password(new_password, user=request.user)
        except ValidationError as exc:
            errors["new_password"] = " ".join(exc.messages)
        if not errors:
            request.user.set_password(new_password)
            request.user.save(update_fields=["password"])
            update_session_auth_hash(request, request.user)
            if profile:
                profile.must_change_password = False
                profile.password_changed_at = timezone.now()
                profile.save(update_fields=["must_change_password", "password_changed_at", "updated_at"])
                if profile.public_role == "workshop_owner" and profile.status == "pending":
                    activate_profile_without_blocking(profile, approved_by=request.user, ip_address=client_ip(request))
                    profile.refresh_from_db(fields=["status"])
            PlatformAuditLog.objects.create(
                actor=request.user,
                action="password_changed",
                target_user=request.user,
                description="کاربر رمز عبور خود را تغییر داد.",
                ip_address=client_ip(request),
            )
            messages.success(request, "رمز عبور با موفقیت تغییر کرد.")
            return redirect(role_home_url(request.user))
    return render(request, "auth/change_password.html", {"errors": errors, "forced": bool(profile and profile.must_change_password)})



@platform_admin_required
def invoices(request):
    status = (request.GET.get("status") or "").strip()
    q = (request.GET.get("q") or "").strip()
    valid_statuses = {value for value, _label in SaasPurchaseInvoice.STATUS_CHOICES}
    qs = SaasPurchaseInvoice.objects.select_related(
        "organization", "module", "plan", "purchased_by", "approved_by", "discount_code", "referral_user", "card_transfer_proof"
    ).order_by("-created_at")
    if status in valid_statuses:
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(organization__name__icontains=q) | Q(tracking_code__icontains=q))
    if request.method == "POST":
        action = request.POST.get("action")
        invoice = get_object_or_404(SaasPurchaseInvoice.objects.select_related("organization", "module", "plan"), pk=request.POST.get("invoice_id"))
        if action in {"approve_card_transfer", "reject_card_transfer"}:
            with transaction.atomic():
                # module/plan are nullable FKs, so select_related creates LEFT
                # JOINs. PostgreSQL cannot lock their nullable sides; lock the
                # invoice row only while retaining joined data for activation.
                invoice = SaasPurchaseInvoice.objects.select_for_update(of=("self",)).select_related("organization", "module", "plan").get(pk=invoice.pk)
                proof = SaasCardTransferProof.objects.select_for_update().filter(invoice=invoice).first()
                if not proof or proof.status != SaasCardTransferProof.STATUS_SUBMITTED or invoice.is_settled or invoice.status == "cancelled":
                    messages.error(request, "این رسید دیگر در وضعیت قابل بررسی نیست.")
                elif action == "approve_card_transfer":
                    try:
                        confirmed_amount = parse_amount_toman(request.POST.get("confirmed_amount_toman"))
                    except ValidationError as exc:
                        messages.error(request, "; ".join(exc.messages))
                    else:
                        expected_confirmation_amount = card_transfer_confirmation_amount(invoice)
                        if not card_transfer_amounts_match(invoice, proof, confirmed_amount):
                            PlatformAuditLog.objects.create(
                                actor=request.user,
                                action="saas_card_transfer_reviewed",
                                organization=invoice.organization,
                                description=f"تطبیق رسید و مبلغ خالص تأیید فاکتور {invoice.id} ناموفق بود؛ فعال‌سازی انجام نشد.",
                                metadata={
                                    "invoice_id": invoice.id,
                                    "reference_code": proof.reference_code,
                                    "claimed_gross_amount_toman": str(proof.amount_toman),
                                    "invoice_gross_amount_toman": str(invoice.amount_toman),
                                    "invoice_tax_amount_toman": str(invoice.tax_amount_toman or 0),
                                    "expected_confirmation_amount_toman": str(expected_confirmation_amount),
                                    "attempted_confirmed_amount_toman": str(confirmed_amount),
                                    "decision": "amount_mismatch",
                                },
                                ip_address=client_ip(request),
                            )
                            if invoice.kind == "sms_topup":
                                messages.error(request, "مبلغ رسید باید با جمع فاکتور شامل مالیات برابر باشد و مبلغ تأییدشده پس از کسر مالیات باید با اصل شارژ برابر باشد؛ تا آن زمان اعتبار فعال نمی‌شود.")
                            else:
                                messages.error(request, "مبلغ تأییدشده باید با مبلغ اعلامی رسید و مبلغ نهایی فاکتور یکسان باشد؛ تا آن زمان دسترسی فعال نمی‌شود.")
                        else:
                            proof.confirmed_amount_toman = confirmed_amount
                            proof.status = SaasCardTransferProof.STATUS_APPROVED
                            proof.reviewed_by = request.user
                            proof.reviewed_at = timezone.now()
                            proof.review_note = (request.POST.get("note") or "").strip()
                            proof.save(update_fields=["confirmed_amount_toman", "status", "reviewed_by", "reviewed_at", "review_note", "updated_at"])
                            _activate_saas_invoice(invoice, paid_by=request.user, gateway_note="تأیید رسید کارت به کارت SaaS", settled_status="manual_approved", audit_action="saas_invoice_manual_approved")
                            PlatformAuditLog.objects.create(actor=request.user, action="saas_card_transfer_reviewed", organization=invoice.organization, description=f"رسید کارت به کارت فاکتور {invoice.id} تأیید شد.", metadata={"invoice_id": invoice.id, "reference_code": proof.reference_code, "claimed_amount_toman": str(proof.amount_toman), "confirmed_amount_toman": str(confirmed_amount)}, ip_address=client_ip(request))
                            if invoice.kind == "sms_topup":
                                messages.success(request, "مبلغ خالص شارژ پس از کسر مالیات تأیید شد و اعتبار پیامک فعال شد.")
                            else:
                                messages.success(request, "مبلغ رسید تأیید شد و دسترسی فاکتور فعال شد.")
                else:
                    proof.status = SaasCardTransferProof.STATUS_REJECTED
                    proof.reviewed_by = request.user
                    proof.reviewed_at = timezone.now()
                    proof.review_note = (request.POST.get("note") or "رسید برای تأیید کافی نیست.").strip()
                    proof.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note", "updated_at"])
                    PlatformAuditLog.objects.create(actor=request.user, action="saas_card_transfer_reviewed", organization=invoice.organization, description=f"رسید کارت به کارت فاکتور {invoice.id} رد شد.", metadata={"invoice_id": invoice.id, "reference_code": proof.reference_code, "claimed_amount_toman": str(proof.amount_toman), "decision": "rejected"}, ip_address=client_ip(request))
                    messages.warning(request, "رسید رد شد؛ کاربر می‌تواند رسید اصلاح‌شده ثبت کند.")
            return redirect(f"{request.path}?status={status}" if status else request.path)
        if action == "approve_invoice" and invoice.status in {"draft", "pending_payment"}:
            if invoice.gateway_code == "card_transfer":
                messages.error(request, "فاکتور کارت‌به‌کارت فقط پس از تأیید مبلغ در بخش رسیدها قابل فعال‌سازی است.")
            else:
                with transaction.atomic():
                    invoice = SaasPurchaseInvoice.objects.select_for_update(of=("self",)).select_related("organization", "module", "plan").get(pk=invoice.pk)
                    _activate_saas_invoice(
                        invoice,
                        paid_by=request.user,
                        gateway_note=(request.POST.get("note") or "تأیید دستی از منوی فاکتور و فروش").strip(),
                        settled_status="manual_approved",
                        audit_action="saas_invoice_manual_approved",
                    )
                    PlatformAuditLog.objects.create(actor=request.user, action="saas_invoice_manual_approved", organization=invoice.organization, description=f"فاکتور {invoice.title} از منوی فاکتور و فروش تأیید شد.", ip_address=client_ip(request))
                messages.success(request, "فاکتور تأیید و دسترسی یا شارژ مرتبط فعال شد.")
        elif action == "cancel_invoice" and invoice.status not in {"paid", "manual_approved"}:
            with transaction.atomic():
                invoice = SaasPurchaseInvoice.objects.select_for_update().get(pk=invoice.pk)
                proof = SaasCardTransferProof.objects.select_for_update().filter(invoice=invoice).first()
                if invoice.is_settled:
                    messages.error(request, "فاکتور تسویه‌شده قابل لغو نیست.")
                elif proof and proof.status == SaasCardTransferProof.STATUS_SUBMITTED:
                    messages.error(request, "ابتدا رسید کارت‌به‌کارت را بررسی و رد کنید؛ سپس فاکتور قابل لغو است.")
                else:
                    invoice.status = "cancelled"
                    invoice.note = "\n".join(x for x in [invoice.note, (request.POST.get("note") or "لغو از منوی فاکتور و فروش").strip()] if x)
                    invoice.save(update_fields=["status", "note", "updated_at"])
                    messages.warning(request, "فاکتور لغو شد.")
        else:
            messages.error(request, "عملیات برای وضعیت فعلی فاکتور مجاز نیست.")
        return redirect(f"{request.path}?status={status}" if status else request.path)
    stats = {"all": SaasPurchaseInvoice.objects.count()}
    for value, _label in SaasPurchaseInvoice.STATUS_CHOICES:
        stats[value] = SaasPurchaseInvoice.objects.filter(status=value).count()
    return render(request, "saas/invoices.html", {"invoices": qs[:300], "status": status, "q": q, "status_choices": SaasPurchaseInvoice.STATUS_CHOICES, "stats": stats})

@platform_admin_required
def support_enter(request, organization_id):
    organization = get_object_or_404(Organization, pk=organization_id)
    request.session["support_organization_id"] = organization.id
    PlatformAuditLog.objects.create(actor=request.user, action="impersonation_started", organization=organization, description="مدیر پلتفرم وارد نمای پشتیبانی پنل کاربر شد.", ip_address=client_ip(request))
    messages.warning(request, f"اکنون در نمای پشتیبانی {organization.name} هستید.")
    if organization.organization_type == Organization.TYPE_SUPPLIER:
        return redirect("repairs:parts_market")
    if organization.organization_type == Organization.TYPE_WORKSHOP:
        return redirect("dashboard")
    return redirect("saas:account_home")


@platform_admin_required
@require_POST
def support_enter_user(request, organization_id, user_id):
    organization = get_object_or_404(Organization, pk=organization_id)
    target = get_object_or_404(User, pk=user_id)
    belongs = (
        organization.owner_id == target.id
        or OrganizationMembership.objects.filter(
            organization=organization,
            user=target,
            status="active",
        ).exists()
    )
    if not belongs:
        messages.error(request, "این کاربر دسترسی فعال به فضای کاری انتخاب‌شده ندارد.")
        return redirect("saas:user_detail", user_id=target.id)
    if not target.is_active:
        messages.error(request, "حساب این کاربر غیرفعال است و امکان ورود به پنل او وجود ندارد.")
        return redirect("saas:user_detail", user_id=target.id)

    admin_id = request.user.id
    PlatformAuditLog.objects.create(
        actor=request.user,
        action="impersonation_started",
        organization=organization,
        target_user=target,
        description=f"مدیر پلتفرم وارد پنل واقعی کاربر {target.username} شد.",
        ip_address=client_ip(request),
    )
    login(request, target, backend="django.contrib.auth.backends.ModelBackend")
    request.session["support_admin_user_id"] = admin_id
    request.session["support_target_user_id"] = target.id
    request.session["support_organization_id"] = organization.id
    request.session["support_started_at"] = timezone.now().isoformat()
    messages.warning(request, f"ورود پشتیبانی با هویت {target.get_full_name() or target.username} فعال شد.")
    return redirect(role_home_url(target))


@login_required(login_url="/login/")
@require_POST
def support_exit(request):
    admin_id = request.session.get("support_admin_user_id")
    if admin_id:
        admin = User.objects.filter(pk=admin_id, is_superuser=True, is_active=True).first()
        if not admin:
            return HttpResponseForbidden("نشست مدیر پشتیبان معتبر نیست.")
        organization_id = request.session.get("support_organization_id")
        organization = Organization.objects.filter(pk=organization_id).first() if organization_id else None
        target = request.user
        PlatformAuditLog.objects.create(
            actor=admin,
            action="impersonation_ended",
            organization=organization,
            target_user=target,
            description=f"ورود پشتیبانی به حساب {target.username} پایان یافت.",
            ip_address=client_ip(request),
        )
        login(request, admin, backend="django.contrib.auth.backends.ModelBackend")
        for key in (
            "support_admin_user_id",
            "support_target_user_id",
            "support_organization_id",
            "support_started_at",
        ):
            request.session.pop(key, None)
        return redirect("saas:user_detail", user_id=target.id)

    if not request.user.is_superuser:
        return HttpResponseForbidden("نمای پشتیبانی فعالی وجود ندارد.")
    organization_id = request.session.pop("support_organization_id", None)
    organization = Organization.objects.filter(pk=organization_id).first() if organization_id else None
    PlatformAuditLog.objects.create(actor=request.user, action="impersonation_ended", organization=organization, description="نمای پشتیبانی پایان یافت.", ip_address=client_ip(request))
    return redirect("saas:dashboard")


@catalog_access_required
def module_catalog(request):
    if not ProductModule.objects.exists() or not SubscriptionPlan.objects.exists():
        ensure_default_plans()
    organization = request.organization
    is_supplier_route = (getattr(request, "path_info", "") or "").startswith("/supplier/catalog/")
    supplier_organization = supplier_organization_for_user(request.user, create_if_missing=True) if is_supplier_route else None
    if supplier_organization:
        organization = supplier_organization
        request.organization = organization
    elif not organization:
        organization = request.organization
    if not organization:
        messages.error(request, "برای خرید ماژول، ابتدا کسب‌وکار شما باید در سامانه ثبت و تأیید شود.")
        return redirect("saas:account_status")
    catalog_url_name = "saas:supplier_module_catalog" if getattr(organization, "organization_type", "") == Organization.TYPE_SUPPLIER else "saas:module_catalog"
    catalog_subscription_state = subscription_state_for(organization)
    if request.method == "POST":
        action = request.POST.get("action") or "buy_module"
        if action == "buy_sms_credit":
            current_state = subscription_state_for(organization)
            if not current_state.get("sms_wallet_enabled"):
                messages.error(request, "شارژ پیامک در پلن رایگان فعال نیست. برای استفاده از پیامک، ابتدا یک پلن غیررایگان تهیه کنید.")
                return redirect(catalog_url_name)
            amount = positive_money(request.POST.get("amount_toman"))
            if amount < Decimal("50000") or amount > Decimal("20000000"):
                messages.error(request, "مبلغ شارژ پیامک باید بین ۵۰ هزار تا ۲۰ میلیون تومان باشد.")
                return redirect(catalog_url_name)
            tax_setting = PlatformTaxSetting.current()
            tax_percent = Decimal(tax_setting.charge_tax_percent or 0) if tax_setting.is_enabled else Decimal("0")
            tax_amount = (amount * tax_percent / Decimal("100")).quantize(Decimal("1"))
            total_amount = amount + tax_amount
            invoice = SaasPurchaseInvoice.objects.create(
                organization=organization,
                kind="sms_topup",
                title=f"شارژ پیامک پنل - {int(amount):,} تومان",
                subtotal_toman=amount,
                tax_percent=tax_percent,
                tax_amount_toman=tax_amount,
                amount_toman=total_amount,
                status="pending_payment",
                purchased_by=request.user,
                note="فاکتور شارژ پولی پیامک پنل.",
            )
            PlatformAuditLog.objects.create(actor=request.user, action="saas_invoice_created", organization=organization, description=f"فاکتور شارژ پیامک #{invoice.id} ایجاد شد.", ip_address=client_ip(request))
            messages.success(request, f"فاکتور شارژ صادر شد: اصل شارژ {int(amount):,} تومان + مالیات {int(tax_amount):,} تومان. پس از پرداخت فقط اصل شارژ به اعتبار پیامک افزوده می‌شود.")
            pay_url_name = "saas:supplier_module_invoice_pay" if getattr(organization, "organization_type", "") == Organization.TYPE_SUPPLIER else "saas:module_invoice_pay"
            return redirect(pay_url_name, invoice_id=invoice.id)
        if action in {"upgrade_annual", "buy_plan"}:
            plan_id = request.POST.get("plan_id")
            if plan_id:
                plan = get_object_or_404(SubscriptionPlan, pk=plan_id, is_active=True, is_public=True)
            else:
                plan = get_object_or_404(SubscriptionPlan, code="annual-panel", is_active=True, is_public=True)
            if Decimal(plan.price_toman or 0) <= 0:
                messages.info(request, "این پلن رایگان است و فاکتور پرداخت برای آن صادر نمی‌شود.")
                return redirect(catalog_url_name)
            try:
                pricing = commerce_adjustment_from_request(
                    request, plan.effective_price_toman, "plan", organization
                )
            except ValidationError as exc:
                messages.error(request, exc.messages[0])
                return redirect(catalog_url_name)
            invoice = SaasPurchaseInvoice.objects.create(
                organization=organization,
                plan=plan,
                kind="annual_panel",
                title=f"ارتقا به {plan.name}",
                **pricing,
                status="pending_payment",
                purchased_by=request.user,
                note="فاکتور ارتقای پنل به سالانه از کاتالوگ امکانات.",
            )
            if invoice.amount_toman <= 0:
                with transaction.atomic():
                    locked = SaasPurchaseInvoice.objects.select_for_update().get(pk=invoice.pk)
                    _activate_saas_invoice(
                        locked,
                        paid_by=request.user,
                        gateway_note="تسویه کامل با کد تخفیف",
                    )
                messages.success(request, "تخفیف کامل اعمال و پلن بدون نیاز به درگاه فعال شد.")
                return redirect(catalog_url_name)
            PlatformAuditLog.objects.create(actor=request.user, action="saas_invoice_created", organization=organization, description=f"فاکتور ارتقای پنل #{invoice.id} ایجاد شد.", ip_address=client_ip(request))
            messages.success(request, "فاکتور ارتقای پنل سالانه صادر شد. برای پرداخت به صفحه فاکتور هدایت شدید.")
            pay_url_name = "saas:supplier_module_invoice_pay" if getattr(organization, "organization_type", "") == Organization.TYPE_SUPPLIER else "saas:module_invoice_pay"
            return redirect(pay_url_name, invoice_id=invoice.id)
        if not catalog_subscription_state.get("can_purchase_modules"):
            if catalog_subscription_state.get("is_free_plan"):
                messages.error(request, "پنل فعلی شما رایگان است و امکان خرید هیچ ماژولی را ندارد. برای خرید ماژول‌ها، ابتدا پنل سالانه را تهیه و فعال کنید.")
            elif catalog_subscription_state.get("is_test_plan"):
                messages.error(request, "در دورهٔ آزمایشی ماژول‌ها فعال‌اند و خرید جداگانه ممکن نیست. پس از ارتقا به پنل سالانه می‌توانید ماژول بخرید.")
            else:
                messages.error(request, "خرید ماژول فقط پس از فعال‌سازی پنل سالانه امکان‌پذیر است.")
            return redirect(catalog_url_name)
        single_module_id = request.POST.get("single_module_id")
        if single_module_id:
            module_ids = [single_module_id]
        else:
            module_ids = request.POST.getlist("module_ids") or ([request.POST.get("module_id")] if request.POST.get("module_id") else [])
        module_ids = [value for value in module_ids if str(value).isdigit()]
        selected = list(ProductModule.objects.filter(pk__in=module_ids, is_active=True).order_by("sort_order", "name"))
        if not selected:
            messages.error(request, "حداقل یک ماژول را انتخاب کنید.")
            return redirect(catalog_url_name)
        supplier_module_codes = {"sms", "online-payment", "analytics", "courier", "parts-market", "inventory", "accounting"}
        current_modules = {
            row.module_id: row
            for row in OrganizationModuleSubscription.objects.filter(
                organization=organization,
                module_id__in=[module.id for module in selected],
                status="active",
            )
        }
        purchasable = []
        for module in selected:
            if getattr(organization, "organization_type", "") == Organization.TYPE_SUPPLIER and module.code not in supplier_module_codes:
                continue
            if module.is_core:
                continue
            current_module = current_modules.get(module.id)
            if current_module and current_module.is_usable and current_module.ends_at and current_module.ends_at > timezone.now() + timedelta(days=30):
                continue
            if current_module and not current_module.is_usable:
                current_module.status = "expired"
                current_module.save(update_fields=["status", "updated_at"])
            purchasable.append(module)
        if not purchasable:
            messages.info(request, "ماژول انتخاب‌شده قابل خرید نیست یا هنوز بیش از ۳۰ روز اعتبار دارد.")
            return redirect(catalog_url_name)
        total = sum((Decimal(module.monthly_price_toman or 0) for module in purchasable), Decimal("0"))
        try:
            pricing = commerce_adjustment_from_request(request, total, "module", organization)
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
            return redirect(catalog_url_name)
        with transaction.atomic():
            invoice = SaasPurchaseInvoice.objects.create(
                organization=organization, kind="module_bundle" if len(purchasable) > 1 else "module",
                module=purchasable[0] if len(purchasable) == 1 else None,
                title=(f"خرید {len(purchasable)} ماژول" if len(purchasable) > 1 else f"خرید ماژول {purchasable[0].name}"),
                **pricing, status="pending_payment", purchased_by=request.user,
                note="فاکتور یکپارچه خرید ماژول‌های انتخاب‌شده از کاتالوگ پنل.",
            )
            for module in purchasable:
                module_price = Decimal(module.monthly_price_toman or 0)
                SaasPurchaseInvoiceItem.objects.create(invoice=invoice, module=module, title=module.name, unit_price_toman=module_price, amount_toman=module_price)
        if invoice.amount_toman <= 0:
            with transaction.atomic():
                locked = SaasPurchaseInvoice.objects.select_for_update().get(pk=invoice.pk)
                _activate_saas_invoice(
                    locked,
                    paid_by=request.user,
                    gateway_note="تسویه کامل با کد تخفیف",
                )
            messages.success(request, "تخفیف کامل اعمال و ماژول‌ها بدون نیاز به درگاه فعال شدند.")
            return redirect(catalog_url_name)
        PlatformAuditLog.objects.create(actor=request.user, action="saas_invoice_created", organization=organization, description=f"فاکتور یکپارچه {len(purchasable)} ماژول #{invoice.id} ایجاد شد.", ip_address=client_ip(request))
        messages.success(request, "یک فاکتور برای همه ماژول‌های انتخاب‌شده صادر شد.")
        pay_url_name = "saas:supplier_module_invoice_pay" if getattr(organization, "organization_type", "") == Organization.TYPE_SUPPLIER else "saas:module_invoice_pay"
        return redirect(pay_url_name, invoice_id=invoice.id)
    active_codes = active_module_codes_for(organization)
    supplier_module_codes = {"sms", "online-payment", "analytics", "courier", "parts-market", "inventory", "accounting"}
    module_qs = ProductModule.objects.filter(is_active=True).exclude(code="iranfixit-migration").order_by("category", "sort_order", "name")
    if getattr(organization, "organization_type", "") == Organization.TYPE_SUPPLIER:
        module_qs = module_qs.filter(code__in=supplier_module_codes)
    module_icon_map = {
        "accounting": "landmark", "inventory": "warehouse", "parts-market": "package-search",
        "sms": "message-square-text", "online-payment": "credit-card", "analytics": "chart-no-axes-combined",
        "courier": "bike", "ai-repair-guide": "sparkles", "user-management": "users-round",
        "online-acceptance": "clipboard-plus", "auction": "gavel",
    }
    modules = []
    for module in module_qs:
        module.is_purchased = module.code in active_codes
        module.catalog_price_toman = Decimal(module.monthly_price_toman or 0)
        module.catalog_icon = module.icon or module_icon_map.get(module.code, "blocks")
        if getattr(organization, "organization_type", "") == Organization.TYPE_SUPPLIER and module.code == "courier":
            module.catalog_name = "پیک موتوری شهری یک‌ساله"
            module.catalog_description = "فعال‌سازی ارسال با پیک موتوری برای سفارش‌های داخل همان شهر به مدت ۱۲ ماه."
        else:
            module.catalog_name = module.name
            module.catalog_description = module.description
        modules.append(module)
    active_subscription = active_subscription_for(organization)
    available_plans = list(
        SubscriptionPlan.objects.filter(is_active=True, is_public=True)
        .prefetch_related("module_accesses__module")
        .order_by("sort_order", "price_toman")
    )
    current_plan_id = active_subscription.plan_id if active_subscription else None
    for plan in available_plans:
        plan.is_current = plan.id == current_plan_id
    annual_plan = SubscriptionPlan.objects.filter(code="annual-panel", is_active=True).first()
    invoice_history = (
        SaasPurchaseInvoice.objects.filter(organization=organization)
        .select_related("module", "plan", "discount_code", "referral_user", "purchased_by")
        .prefetch_related("items__module")
        .order_by("-created_at")
    )
    invoice_page = Paginator(invoice_history, 10).get_page(request.GET.get("invoice_page") or 1)
    catalog_subscription_state = subscription_state_for(organization)
    return render(request, "saas/module_catalog.html", {
        "organization": organization,
        "modules": modules,
        "active_subscription": active_subscription,
        "available_plans": available_plans,
        "annual_plan": annual_plan,
        "invoice_page": invoice_page,
        "active_codes": active_codes,
        "is_supplier_catalog": getattr(organization, "organization_type", "") == Organization.TYPE_SUPPLIER,
        "sms_wallet_enabled": catalog_subscription_state.get("sms_wallet_enabled", False),
        "can_purchase_modules": catalog_subscription_state.get("can_purchase_modules", False),
        "is_test_plan": catalog_subscription_state.get("is_test_plan", False),
        "is_free_plan": catalog_subscription_state.get("is_free_plan", False),
        "sms_credit_balance_toman": catalog_subscription_state.get("sms_credit_balance", 0),
        "sms_topup_amounts": [100000, 250000, 500000, 1000000, 2000000],
        "referral_program": ReferralProgramSetting.current(),
    })


@catalog_access_required
def module_invoice_pay(request, invoice_id):
    organization = request.organization
    is_supplier_route = (getattr(request, "path_info", "") or "").startswith("/supplier/catalog/")
    supplier_organization = supplier_organization_for_user(request.user, create_if_missing=True) if is_supplier_route else None
    if supplier_organization:
        organization = supplier_organization
        request.organization = organization
    elif not organization:
        organization = request.organization
    invoice = get_object_or_404(SaasPurchaseInvoice.objects.select_related("organization", "module", "plan", "discount_code", "referral_user").prefetch_related("items__module"), pk=invoice_id, organization=organization)
    gateways = PaymentGatewaySetting.platform_active_list(["sep", "zarinpal", "zibal", "mellat", "sadad"])
    default_gateway = next((gateway for gateway in gateways if gateway.is_default), gateways[0] if gateways else None)
    card_transfer = PlatformCardTransferSetting.current()
    card_transfer_proof = SaasCardTransferProof.objects.filter(invoice=invoice).first()
    if request.method == "POST":
        payment_method = (request.POST.get("payment_method") or ("online" if request.POST.get("gateway") else "")).strip()
        if invoice.is_settled or invoice.status == "cancelled":
            messages.error(request, "این فاکتور دیگر قابل پرداخت نیست.")
        elif card_transfer_proof and card_transfer_proof.status == SaasCardTransferProof.STATUS_SUBMITTED:
            messages.error(request, "رسید کارت‌به‌کارت در انتظار بررسی است؛ تا تعیین نتیجه روش پرداخت دیگری ثبت نکنید.")
        elif payment_method == "card_transfer":
            try:
                with transaction.atomic():
                    invoice, card_transfer_proof = submit_saas_card_transfer(
                        invoice_id=invoice.id,
                        organization_id=organization.id,
                        actor=request.user,
                        amount_toman=request.POST.get("amount_toman"),
                        transferred_at=request.POST.get("transferred_date"),
                        reference_code=request.POST.get("reference_code"),
                        transferred_time=request.POST.get("transferred_time"),
                    )
                    PlatformAuditLog.objects.create(actor=request.user, action="saas_card_transfer_submitted", organization=organization, description=f"رسید کارت به کارت برای فاکتور {invoice.id} ثبت شد.", metadata={"invoice_id": invoice.id, "reference_code": card_transfer_proof.reference_code, "claimed_amount_toman": str(card_transfer_proof.amount_toman)}, ip_address=client_ip(request))
            except ValidationError as exc:
                messages.error(request, "; ".join(exc.messages))
                return redirect(request.path)
            else:
                messages.success(request, "رسید پرداخت ثبت شد و پس از تطبیق مبلغ توسط سوپرادمین دسترسی فعال می‌شود.")
                return redirect(request.path)
        elif payment_method == "online":
            gateway_code = (request.POST.get("gateway") or "").strip()
            allowed_gateways = {item.gateway for item in gateways}
            if gateway_code not in allowed_gateways:
                messages.error(request, "درگاه انتخاب‌شده فعال یا آماده پرداخت نیست؛ یکی از درگاه‌های نمایش‌داده‌شده را انتخاب کنید.")
            else:
                gateway = PaymentGatewaySetting.platform_active_one(gateway_code)
                if not gateway or not gateway.is_configured:
                    messages.error(request, "تنظیمات این درگاه در سوپرادمین کامل نیست.")
                else:
                    response = _start_saas_invoice_gateway(request, invoice, gateway)
                    if response is not None:
                        return response
        elif payment_method:
            messages.error(request, "روش پرداخت معتبر نیست.")
    return render(request, "saas/module_invoice_pay.html", {"invoice": invoice, "gateways": gateways, "default_gateway": default_gateway, "card_transfer": card_transfer, "card_transfer_proof": card_transfer_proof})

@never_cache
@sensitive_post_parameters()
@csrf_exempt
@require_http_methods(["GET", "POST"])
def module_invoice_callback(request, invoice_id):
    invoice = get_object_or_404(
        SaasPurchaseInvoice.objects.select_related("organization", "module", "plan", "purchased_by").prefetch_related("items__module"),
        public_id=invoice_id,
    )
    dashboard_url = reverse("saas:supplier_module_catalog") if getattr(invoice.organization, "organization_type", "") == Organization.TYPE_SUPPLIER else reverse("saas:module_catalog")
    result = {
        "success": False, "pending": False, "title": "پرداخت تأیید نشد",
        "message": "بازگشت از درگاه معتبر نبود یا پرداخت توسط درگاه تأیید نشد.",
        "reference": "", "gateway": _gateway_display_name(invoice.gateway_code),
    }

    # Idempotent replay: an already-settled invoice must not depend on the
    # current state of gateway settings or a second PSP verification request.
    if invoice.status in {"paid", "manual_approved"} and invoice.paid_at:
        result.update({
            "success": True, "title": "پرداخت قبلاً تأیید شده است",
            "message": "فاکتور تسویه و دسترسی مربوط روی پنل فعال است.",
            "reference": invoice.tracking_code,
        })
        return render(request, "saas/module_invoice_callback.html", {"invoice": invoice, "result": result, "dashboard_url": dashboard_url})

    gateway = PaymentGatewaySetting.platform_active_one(invoice.gateway_code)
    if not gateway:
        result.update({
            "pending": True, "title": "پرداخت نیازمند بررسی است",
            "message": "تنظیم درگاه در دسترس نیست. دوباره پرداخت نکنید؛ نتیجه همین تراکنش باید توسط مدیریت بررسی شود.",
        })
        return render(request, "saas/module_invoice_callback.html", {"invoice": invoice, "result": result, "dashboard_url": dashboard_url}, status=202)

    success = False
    uncertain = False
    reference = ""
    gateway_message = ""
    if gateway.gateway == "zarinpal":
        status = (request.GET.get("Status") or request.POST.get("Status") or "").upper()
        authority = request.GET.get("Authority") or request.POST.get("Authority") or ""
        authority_matches = bool(authority and invoice.tracking_code and hmac.compare_digest(str(authority), str(invoice.tracking_code)))
        if status == "OK" and authority_matches:
            verify_url = "https://sandbox.zarinpal.com/pg/v4/payment/verify.json" if gateway.sandbox else gateway.verify_url
            data = _gateway_post_json(verify_url, {"merchant_id": gateway.merchant_id, "amount": int(Decimal(invoice.amount_toman or 0)), "authority": authority}, gateway.timeout_seconds)
            if data.get("errors"):
                uncertain = True
            else:
                response_data = data.get("data") or {}
                try:
                    code = int(response_data.get("code") or 0)
                except (TypeError, ValueError):
                    code = 0
                success = code in {100, 101}
                reference = str(response_data.get("ref_id") or authority)
                gateway_message = "پرداخت قبلاً تأیید شده بود و دسترسی شما همگام شد." if code == 101 else "پرداخت با موفقیت تأیید شد."
    elif gateway.gateway == "zibal":
        track_id = request.GET.get("trackId") or request.POST.get("trackId") or ""
        success_flag = request.GET.get("success") or request.POST.get("success") or ""
        track_matches = bool(track_id and invoice.tracking_code and hmac.compare_digest(str(track_id), str(invoice.tracking_code)))
        if track_matches and success_flag in {"1", "true", "True"}:
            merchant = gateway.merchant_id or ("zibal" if gateway.sandbox else "")
            data = _gateway_post_json(gateway.verify_url, {"merchant": merchant, "trackId": track_id}, gateway.timeout_seconds)
            if data.get("errors"):
                uncertain = True
            else:
                try:
                    success = int(data.get("result") or 0) == 100
                except (TypeError, ValueError):
                    success = False
                reference = str(data.get("refNumber") or data.get("refId") or track_id)
                gateway_message = "پرداخت با موفقیت تأیید شد."

    if success:
        with transaction.atomic():
            locked = SaasPurchaseInvoice.objects.select_for_update().get(pk=invoice.pk)
            _activate_saas_invoice(
                locked, paid_by=locked.purchased_by,
                gateway_note=f"پرداخت آنلاین از {gateway.get_gateway_display()} | مرجع {reference}",
            )
        invoice.refresh_from_db()
        result.update({
            "success": True, "title": "پرداخت موفق",
            "message": gateway_message or "فاکتور پرداخت شد و دسترسی یا اعتبار مربوط روی پنل فعال شد.",
            "reference": reference,
        })
        return render(request, "saas/module_invoice_callback.html", {"invoice": invoice, "result": result, "dashboard_url": dashboard_url})

    if uncertain:
        result.update({
            "pending": True, "title": "نتیجه پرداخت در حال بررسی است",
            "message": "ارتباط با درگاه برای تأیید نهایی کامل نشد. دوباره پرداخت نکنید و همین تراکنش را بعداً بررسی کنید.",
        })
        return render(request, "saas/module_invoice_callback.html", {"invoice": invoice, "result": result, "dashboard_url": dashboard_url}, status=202)

    failure_note = "بازگشت ناموفق یا تأییدنشده از درگاه پرداخت"
    if failure_note not in invoice.note:
        invoice.note = "\n".join(x for x in [invoice.note, failure_note] if x)[-2000:]
        invoice.save(update_fields=["note", "updated_at"])
    return render(request, "saas/module_invoice_callback.html", {"invoice": invoice, "result": result, "dashboard_url": dashboard_url}, status=400)


@workshop_admin_required
def workshop_staff(request):
    organization = request.organization
    allowed_roles = [("secretary", "منشی"), ("technician", "تعمیرکار داخلی"), ("accountant", "حسابدار"), ("reception", "پذیرش")]
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create":
            role = request.POST.get("role")
            phone = normalize_phone(request.POST.get("phone"))
            first_name = (request.POST.get("first_name") or "").strip()
            last_name = (request.POST.get("last_name") or "").strip()
            password = request.POST.get("password") or ""
            active_subscription = active_subscription_for(organization)
            active_internal_users = OrganizationMembership.objects.filter(
                organization=organization, is_internal_account=True, status="active"
            ).count()
            max_internal_users = active_subscription.plan.max_internal_users if active_subscription else 0
            if max_internal_users and active_internal_users >= max_internal_users:
                messages.error(request, "سقف کاربران داخلی پلن فعلی تکمیل شده است؛ ابتدا پلن اشتراک را ارتقا دهید.")
            elif role not in dict(allowed_roles):
                messages.error(request, "این نقش از داخل پنل تعمیرگاه قابل ایجاد نیست.")
            elif len(phone) != 11 or not phone.startswith("09"):
                messages.error(request, "شماره موبایل معتبر وارد کنید.")
            elif User.objects.filter(username=phone).exists():
                messages.error(request, "این شماره قبلاً حساب دارد؛ برای اتصال حساب موجود با مدیر پلتفرم هماهنگ کنید.")
            elif len(password) < 8:
                messages.error(request, "رمز عبور باید حداقل ۸ کاراکتر باشد.")
            else:
                with transaction.atomic():
                    user = User.objects.create_user(username=phone, password=password, first_name=first_name, last_name=last_name)
                    profile = AccountProfile.objects.create(
                        user=user, public_role="workshop_staff", status="active",
                        phone=phone, organization_name=organization.name,
                    )
                    membership = OrganizationMembership.objects.create(
                        organization=organization,
                        user=user,
                        role=role,
                        status="active",
                        is_primary=True,
                        is_internal_account=True,
                        created_by=request.user,
                    )
                    sync_membership_group(membership)
                    if role == "technician":
                        reconcile_result = reconcile_technician_membership_record(
                            membership.pk, force_active=False
                        )
                        if not reconcile_result.get("ok"):
                            raise RuntimeError(
                                f"internal technician reconciliation failed: {reconcile_result.get('status')}"
                            )
                    try:
                        from repairs.models import PersonProfile
                        PersonProfile.objects.create(
                            organization=organization,
                            name=first_name or phone,
                            family_name=last_name,
                            kind=(
                                "technician" if role == "technician"
                                else "accountant" if role == "accountant"
                                else "reception"
                            ),
                            role_title=dict(allowed_roles)[role],
                            phone=phone,
                            access_level="finance" if role == "accountant" else "operator",
                            is_active=True,
                            note="حساب داخلی ایجادشده از پنل تعمیرگاه.",
                        )
                    except Exception:
                        pass
                    PlatformAuditLog.objects.create(actor=request.user, action="staff_created", organization=organization, target_user=user, description=f"کاربر داخلی با نقش {membership.get_role_display()} ایجاد شد.", ip_address=client_ip(request))
                messages.success(request, "حساب داخلی ساخته شد.")
        elif action == "edit":
            membership = get_object_or_404(
                OrganizationMembership.objects.select_related("user", "user__saas_profile"),
                pk=request.POST.get("membership_id"),
                organization=organization,
                is_internal_account=True,
            )
            role = (request.POST.get("role") or "").strip()
            # Legacy inline forms can omit this field. In that case preserve
            # the already-verified login/mobile instead of rejecting an edit
            # that only changes role or name.
            phone = normalize_phone(request.POST.get("phone")) or normalize_phone(
                membership.user.username
            ) or normalize_phone(getattr(getattr(membership.user, "saas_profile", None), "phone", ""))
            first_name = (request.POST.get("first_name") or "").strip()
            last_name = (request.POST.get("last_name") or "").strip()
            new_password = request.POST.get("new_password") or ""
            old_role = membership.role
            old_phone = membership.user.username
            if role not in dict(allowed_roles):
                messages.error(request, "نقش انتخاب‌شده برای کاربر داخلی معتبر نیست.")
            elif len(phone) != 11 or not phone.startswith("09"):
                messages.error(request, "شماره موبایل معتبر وارد کنید.")
            elif User.objects.filter(username=phone).exclude(pk=membership.user_id).exists():
                messages.error(request, "این شماره موبایل متعلق به حساب دیگری است.")
            elif AccountProfile.objects.filter(phone=phone).exclude(user_id=membership.user_id).exists():
                messages.error(request, "این شماره موبایل در پروفایل کاربر دیگری ثبت شده است.")
            elif new_password and len(new_password) < 8:
                messages.error(request, "رمز جدید باید حداقل ۸ کاراکتر باشد؛ برای حفظ رمز فعلی این فیلد را خالی بگذارید.")
            else:
                with transaction.atomic():
                    user = membership.user
                    user.username = phone
                    user.first_name = first_name
                    user.last_name = last_name
                    if new_password:
                        user.set_password(new_password)
                    user.save()
                    profile = getattr(user, "saas_profile", None)
                    if profile:
                        profile.phone = phone
                        profile.organization_name = organization.name
                        profile.save(update_fields=["phone", "organization_name", "updated_at"])
                    membership.role = role
                    membership.save(update_fields=["role", "updated_at"])
                    sync_membership_group(membership)
                    if role == "technician":
                        reconcile_result = reconcile_technician_membership_record(membership.pk, force_active=False)
                        if not reconcile_result.get("ok"):
                            raise RuntimeError(f"internal technician reconciliation failed: {reconcile_result.get('status')}")
                    elif old_role == "technician":
                        set_technician_membership_status(organization.id, membership.user_id, "inactive")
                    try:
                        from repairs.models import PersonProfile
                        person = (
                            PersonProfile.objects.filter(organization=organization, phone=old_phone).order_by("id").first()
                            or PersonProfile.objects.filter(organization=organization, phone=phone).order_by("id").first()
                        )
                        if not person:
                            person = PersonProfile(organization=organization)
                        person.name = first_name or phone
                        person.family_name = last_name
                        person.kind = "technician" if role == "technician" else "accountant" if role == "accountant" else "reception"
                        person.role_title = dict(allowed_roles)[role]
                        person.phone = phone
                        person.access_level = "finance" if role == "accountant" else "operator"
                        person.is_active = membership.status == "active"
                        person.note = "حساب داخلی مدیریت‌شده از پنل تعمیرگاه."
                        person.save()
                    except Exception:
                        logger.exception("Failed to sync edited internal staff PersonProfile", extra={"membership_id": membership.pk})
                    PlatformAuditLog.objects.create(
                        actor=request.user, action="staff_updated", organization=organization, target_user=user,
                        description=f"اطلاعات کاربر داخلی و نقش او به {membership.get_role_display()} ویرایش شد.",
                        ip_address=client_ip(request),
                    )
                messages.success(request, "اطلاعات کاربر داخلی ویرایش شد.")
        elif action in {"activate", "suspend"}:
            membership = get_object_or_404(OrganizationMembership, pk=request.POST.get("membership_id"), organization=organization, is_internal_account=True)
            if membership.user_id == request.user.id:
                messages.error(request, "نمی‌توانید حساب خودتان را از این بخش تعلیق کنید.")
            else:
                membership.status = "active" if action == "activate" else "suspended"
                membership.save(update_fields=["status", "updated_at"])
                profile = getattr(membership.user, "saas_profile", None)
                if profile:
                    profile.status = "active" if action == "activate" else "suspended"
                    profile.save(update_fields=["status", "updated_at"])
                sync_membership_group(membership)
                if membership.role == "technician":
                    if membership.status == "active":
                        reconcile_technician_membership_record(membership.pk, force_active=False)
                    else:
                        set_technician_membership_status(organization.id, membership.user_id, "inactive")
                PlatformAuditLog.objects.create(actor=request.user, action="staff_status_changed", organization=organization, target_user=membership.user, description=f"وضعیت کاربر داخلی به {membership.get_status_display()} تغییر کرد.", ip_address=client_ip(request))
                messages.success(request, "وضعیت حساب تغییر کرد.")
        return redirect("saas:workshop_staff")

    memberships = OrganizationMembership.objects.select_related("user", "user__saas_profile").filter(organization=organization, is_internal_account=True).order_by("role", "user__last_name")
    plan_subscription = organization.subscriptions.select_related("plan").filter(status__in=["trial", "active"], ends_at__gte=timezone.now()).order_by("-ends_at").first()
    max_users = plan_subscription.plan.max_internal_users if plan_subscription else 0
    return render(request, "saas/workshop_staff.html", {"memberships": memberships, "allowed_roles": allowed_roles, "organization": organization, "max_users": max_users, "used_users": memberships.filter(status="active").count()})


@login_required
@require_http_methods(["GET"])
def web_push_config(request):
    return JsonResponse({
        "ok": True,
        "enabled": bool(getattr(settings, "WEB_PUSH_ENABLED", False)),
        "public_key": getattr(settings, "VAPID_PUBLIC_KEY", ""),
        "subscribed": WebPushSubscription.objects.filter(user=request.user, is_active=True).exists(),
        "csrf_token": get_token(request),
    })


@login_required
@require_POST
def web_push_subscribe(request):
    if not getattr(settings, "WEB_PUSH_ENABLED", False):
        return JsonResponse({"ok": False, "error": "اعلان مرورگر روی سرور فعال نشده است."}, status=503)
    try:
        payload = json.loads(request.body.decode("utf-8"))
        endpoint = str(payload.get("endpoint") or "").strip()
        keys = payload.get("keys") or {}
        p256dh = str(keys.get("p256dh") or "").strip()
        auth = str(keys.get("auth") or "").strip()
    except (ValueError, UnicodeDecodeError, AttributeError):
        return JsonResponse({"ok": False, "error": "اطلاعات اشتراک معتبر نیست."}, status=400)
    parsed_endpoint = urlparse(endpoint)
    allowed_suffixes = getattr(settings, "WEB_PUSH_ALLOWED_HOST_SUFFIXES", ())
    endpoint_host = (parsed_endpoint.hostname or "").lower()
    endpoint_allowed = bool(
        parsed_endpoint.scheme == "https"
        and endpoint_host
        and any(endpoint_host == suffix or endpoint_host.endswith("." + suffix) for suffix in allowed_suffixes)
    )
    if not endpoint_allowed or not p256dh or not auth:
        return JsonResponse({"ok": False, "error": "endpoint یا کلیدهای اشتراک معتبر نیست."}, status=400)
    organization = getattr(request, "organization", None)
    if organization and not (
        request.user.is_superuser
        or organization.owner_id == request.user.id
        or OrganizationMembership.objects.filter(organization=organization, user=request.user, status="active").exists()
    ):
        organization = None
    row, _ = WebPushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={
            "user": request.user,
            "organization": organization,
            "p256dh": p256dh,
            "auth": auth,
            "user_agent": (request.META.get("HTTP_USER_AGENT") or "")[:500],
            "is_active": True,
            "failure_count": 0,
        },
    )
    WebPushSubscription.objects.filter(user=request.user, endpoint=endpoint).exclude(pk=row.pk).update(is_active=False)
    return JsonResponse({"ok": True, "message": "اعلان پس‌زمینه برای این دستگاه فعال شد."})


@login_required
@require_POST
def web_push_unsubscribe(request):
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        payload = {}
    endpoint = str(payload.get("endpoint") or "").strip()
    rows = WebPushSubscription.objects.filter(user=request.user)
    if endpoint:
        rows = rows.filter(endpoint=endpoint)
    rows.update(is_active=False, updated_at=timezone.now())
    return JsonResponse({"ok": True})


@login_required
@require_POST
def web_push_test(request):
    from .webpush import send_to_user

    if not WebPushSubscription.objects.filter(user=request.user, is_active=True).exists():
        return JsonResponse({"ok": False, "error": "ابتدا اعلان پس‌زمینه را فعال کنید."}, status=400)
    send_to_user(
        request.user.pk,
        title="آزمون اعلان ایران فیکسیت",
        message="اعلان پس‌زمینه و صدای سیستم برای این دستگاه فعال است.",
        link="/panel/",
        tag="iranfixit-test",
        level="success",
    )
    return JsonResponse({"ok": True})
