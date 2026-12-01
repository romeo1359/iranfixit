from __future__ import annotations

import logging
import re
from time import monotonic
from contextlib import nullcontext
from calendar import monthrange
from datetime import datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify

from .models import (
    AccountProfile,
    Organization,
    OrganizationMembership,
    OrganizationModuleSubscription,
    PlanModule,
    PlatformAuditLog,
    ProductModule,
    Subscription,
    SubscriptionPlan,
)

logger = logging.getLogger(__name__)


ROLE_GROUP_MAP = {
    "workshop_owner": "پنل: مدیر کل",
    "supplier": "پنل: فروشنده قطعه",
    "technician": "سامانه: تعمیرکار مستقل",
    "warranty_company": "سامانه: شرکت گارانتی",
    "courier": "سامانه: پیک مستقل",
    "individual": "سامانه: کاربر عادی",
}

INTERNAL_GROUP_MAP = {
    "owner": "پنل: مدیر کل",
    "admin": "پنل: مدیر کل",
    "manager": "پنل: مدیر",
    "secretary": "پنل: پذیرش",
    "reception": "پنل: پذیرش",
    "accountant": "پنل: مالی",
    "technician": "پنل: تکنسین",
    "parts_seller": "پنل: قطعه‌فروش تعمیرگاه",
    "courier": "پنل: پیک",
}


def public_schema_context():
    """Return a context that targets shared tables without leaking schema state."""
    public_schema = getattr(settings, "PUBLIC_SCHEMA_NAME", "public")
    current_schema = getattr(connection, "schema_name", public_schema)
    if not getattr(settings, "ENABLE_DJANGO_TENANTS", False) or current_schema == public_schema:
        return nullcontext()
    try:
        from django_tenants.utils import schema_context
    except ImportError:  # pragma: no cover - local SQLite/tooling mode.
        return nullcontext()
    return schema_context(public_schema)


def tenant_schema_context(schema_name):
    if not getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        return nullcontext()
    try:
        from django_tenants.utils import schema_context
    except ImportError:  # pragma: no cover
        return nullcontext()
    return schema_context(schema_name)


def operational_schema_for_organization(organization):
    """Locate the schema that owns this organization's real operational rows.

    Shared role domains keep legacy organizations in the controlled default
    schema, while newer/custom domains use their dedicated schema. Selecting by
    real row counts prevents background jobs from backing up an empty mirror.
    """
    organization_id = getattr(organization, "id", None)
    organization_schema = getattr(organization, "schema_name", "") or ""
    if not organization_id or not getattr(settings, "ENABLE_DJANGO_TENANTS", False) or connection.vendor != "postgresql":
        return organization_schema
    cache_key = f"iranfixit:operational-schema:v3:{organization_id}"
    try:
        cached_schema = cache.get(cache_key)
    except Exception:
        cached_schema = None
    if cached_schema:
        return cached_schema
    default_schema_key = "iranfixit:default-operational-schema:v1"
    try:
        default_schema = cache.get(default_schema_key)
    except Exception:
        default_schema = None
    if default_schema is None:
        with public_schema_context():
            default_schema = (
                Organization.objects.filter(is_default=True)
                .exclude(schema_name="")
                .values_list("schema_name", flat=True)
                .first()
                or ""
            )
        try:
            cache.set(default_schema_key, default_schema, 600)
        except Exception:
            pass
    # Prefer a dedicated schema when both candidates are empty. New workspaces
    # should remain physically isolated; Legacy organizations whose schema does
    # not exist naturally fall back to the controlled default schema.
    candidates = list(dict.fromkeys(name for name in [organization_schema, default_schema] if name))
    scored = []
    from billing.models import FinancialTransaction, Invoice
    from customers.models import Customer
    from repairs.models import Repair

    count_models = (Repair, FinancialTransaction, Invoice, Customer)
    for schema_name in candidates:
        try:
            # Keep the same row-count decision as the former four ORM COUNTs,
            # but issue one schema-qualified SQL round trip per candidate schema.
            # This resolver is called for hundreds of tenants while building a
            # supplier's cross-tenant parts market; four network round trips per
            # schema multiplied that page-load time dramatically.
            quoted_schema = connection.ops.quote_name(schema_name)
            subqueries = []
            for model in count_models:
                quoted_table = connection.ops.quote_name(model._meta.db_table)
                subqueries.append(
                    f"(SELECT COUNT(*) FROM {quoted_schema}.{quoted_table} WHERE organization_id = %s)"
                )
            with connection.cursor() as cursor:
                cursor.execute("SELECT " + ", ".join(subqueries), [organization_id] * len(subqueries))
                counts = cursor.fetchone()
            scored.append((schema_name, tuple(counts or ())))
        except Exception:
            continue
    if not scored:
        selected = organization_schema or default_schema
    else:
        selected = max(scored, key=lambda row: row[1])[0]
    if selected:
        try:
            cache.set(cache_key, selected, 600)
        except Exception:
            pass
    return selected


def add_months(value, months):
    months = max(int(months or 0), 1)
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def plan_ends_at(plan, starts_at=None):
    starts_at = starts_at or timezone.now()
    return add_months(starts_at, getattr(plan, "duration_months", 12) or 12)


def unique_org_slug(name: str) -> str:
    base = slugify(name, allow_unicode=True) or "organization"
    base = re.sub(r"-+", "-", base).strip("-")[:150] or "organization"
    slug = base
    index = 2
    while Organization.objects.filter(slug=slug).exists():
        slug = f"{base}-{index}"
        index += 1
    return slug


def ensure_default_modules():
    """Keep the commercial catalogue aligned with the sellable SaaS capabilities."""
    defaults = [
        {"code": "user-management", "name": "مدیریت کاربران", "category": "operations", "description": "تعریف نقش، کاربر داخلی، سطح دسترسی و کنترل عضویت تیم", "icon": "users-round", "monthly_price_toman": 290000, "is_core": True, "sort_order": 10},
        {"code": "accounting", "name": "مدیریت مالی", "category": "sales", "description": "دریافت و پرداخت، بدهی، چک، بانک، تنخواه، هزینه و گزارش جریان نقدی", "icon": "wallet-cards", "monthly_price_toman": 690000, "sort_order": 20},
        {"code": "auctions", "name": "شرکت در مزایده", "category": "sales", "description": "انتشار و مدیریت مزایده و ثبت پیشنهاد کاربران احراز هویت‌شده", "icon": "gavel", "monthly_price_toman": 290000, "sort_order": 30},
        {"code": "courier", "name": "درخواست پیک", "category": "customer", "description": "درخواست دریافت و تحویل دستگاه، نشانی، کرایه و وضعیت مأموریت", "icon": "bike", "monthly_price_toman": 290000, "sort_order": 40},
        {"code": "online-acceptance", "name": "پذیرش آنلاین", "category": "customer", "description": "ثبت درخواست تعمیر توسط مشتری و تبدیل مستقیم آن به پرونده پذیرش", "icon": "clipboard-signature", "monthly_price_toman": 390000, "is_core": True, "sort_order": 50},
        {"code": "online-payment", "name": "پرداخت آنلاین", "category": "sales", "description": "پرداخت امن فاکتور و هزینه پیک با درگاه‌های بانکی قابل تنظیم", "icon": "credit-card", "monthly_price_toman": 490000, "sort_order": 60},
        {"code": "sms", "name": "سیستم پیامک", "category": "automation", "description": "پیامک رویدادهای تعمیر، الگوهای قابل ویرایش و پیگیری ارسال", "icon": "message-square-text", "monthly_price_toman": 390000, "sort_order": 70},
        {"code": "ai-repair-guide", "name": "راهنمایی با هوش مصنوعی", "category": "automation", "description": "پیشنهاد روش تست و تعمیر عیب در پذیرش با ذخیره پاسخ‌ها و رأی کاربران", "icon": "bot", "monthly_price_toman": 490000, "sort_order": 75},
        {"code": "multi-device-acceptance", "name": "پذیرش چند دستگاه", "category": "sales", "description": "ثبت چند گوشی برای یک مشتری در یک پذیرش، با ایجاد پرونده مستقل برای هر دستگاه", "icon": "copy-plus", "monthly_price_toman": 290000, "sort_order": 78},
        {"code": "analytics", "name": "گزارشات حرفه‌ای", "category": "automation", "description": "گزارش مالی، عملکرد تعمیرکار، پذیرش، سود، بدهی و شاخص‌های مدیریتی", "icon": "chart-no-axes-combined", "monthly_price_toman": 590000, "sort_order": 80},
        {"code": "warranty", "name": "گارانتی", "category": "customer", "description": "تعریف ضمانت، پرونده گارانتی و همکاری با شرکت‌های خدمات پس از فروش", "icon": "shield-check", "monthly_price_toman": 390000, "sort_order": 90},
        {"code": "inventory", "name": "انبار و قطعات", "category": "operations", "description": "موجودی، خرید و فروش، گردش قطعه، قیمت و هشدار کمبود", "icon": "boxes", "monthly_price_toman": 390000, "sort_order": 100},
        {"code": "parts-market", "name": "قطعات آنلاین", "category": "sales", "description": "ارسال نیاز قطعه برای تأمین‌کنندگان و دریافت پیشنهاد قیمت و شرایط فروش", "icon": "package-search", "monthly_price_toman": 490000, "sort_order": 110},
    ]
    active_codes = {item["code"] for item in defaults}
    modules = {}
    for payload in defaults:
        code = payload["code"]
        values = {k: v for k, v in payload.items() if k != "code"}
        module, created = ProductModule.objects.get_or_create(code=code, defaults={**values, "is_active": True})
        # Do not overwrite prices or custom text on every page load.  Superadmin edits
        # on the SaaS pricing page must be stable; this function only seeds missing
        # modules and keeps legacy modules active.
        if not created:
            changed = []
            for field in ("category", "icon", "is_core", "sort_order"):
                incoming = values.get(field)
                if getattr(module, field) in (None, "") and incoming not in (None, ""):
                    setattr(module, field, incoming)
                    changed.append(field)
            if not module.is_active:
                module.is_active = True
                changed.append("is_active")
            if changed:
                module.save(update_fields=changed + ["updated_at"])
        modules[code] = module
    # Keep custom modules available. Deactivation should be controlled by the
    # superadmin, not by the seed helper.
    return modules


def ensure_default_plans():
    modules = ensure_default_modules()
    defaults = [
        {
            "code": "free",
            "name": "رایگان",
            "tagline": "برای شروع استفاده از سامانه با سقف ۴۵ پذیرش در ماه",
            "badge_text": "شروع رایگان",
            "period": "yearly",
            "price_toman": 0,
            "duration_months": 18,
            "discount_percent": 0,
            "trial_days": 0,
            "max_internal_users": 2,
            "max_technicians": 1,
            "max_repairs_per_month": 45,
            "storage_mb": 512,
            "sms_quota": 0,
            "allow_parts_market": False,
            "allow_auction": False,
            "allow_accounting": False,
            "allow_api": False,
            "allow_custom_domain": False,
            "is_featured": False,
            "is_public": True,
            "sort_order": 10,
            "module_codes": ["user-management", "online-acceptance"],
        },
        {
            "code": "test-30",
            "name": "پلن تست ۳۰ روزه",
            "tagline": "تمام ماژول‌ها برای ارزیابی واقعی سامانه با ۵ هزار تومان اعتبار پیامک",
            "badge_text": "۳۰ روز آزمایشی",
            "period": "monthly",
            "price_toman": 0,
            "duration_months": 1,
            "discount_percent": 0,
            "trial_days": 30,
            "max_internal_users": 10,
            "max_technicians": 10,
            "max_repairs_per_month": 0,
            "storage_mb": 10240,
            "sms_quota": 0,
            "allow_parts_market": True,
            "allow_auction": True,
            "allow_accounting": True,
            "allow_api": False,
            "allow_custom_domain": False,
            "is_featured": True,
            "is_public": True,
            "sort_order": 15,
            "module_codes": list(modules.keys()),
        },
        {
            "code": "annual-panel",
            "name": "پنل سالانه",
            "tagline": "پنل اصلی بدون محدودیت پذیرش؛ ماژول‌ها جداگانه از کاتالوگ خریداری می‌شوند",
            "badge_text": "پنل اصلی",
            "period": "yearly",
            "price_toman": 9900000,
            "duration_months": 12,
            "discount_percent": 0,
            "trial_days": 0,
            "max_internal_users": 10,
            "max_technicians": 10,
            "max_repairs_per_month": 0,
            "storage_mb": 10240,
            "sms_quota": 0,
            "allow_parts_market": False,
            "allow_auction": False,
            "allow_accounting": False,
            "allow_api": False,
            "allow_custom_domain": False,
            "is_featured": True,
            "is_public": True,
            "sort_order": 20,
            "module_codes": ["user-management", "online-acceptance"],
        },
    ]
    active_plan_codes = {item["code"] for item in defaults}
    plans = []
    for payload in defaults:
        payload = dict(payload)
        code = payload.pop("code")
        module_codes = payload.pop("module_codes", [])
        plan, created = SubscriptionPlan.objects.get_or_create(code=code, defaults=payload)
        if created:
            plan_defaults_applied = True
        else:
            # Preserve superadmin-edited price, limits and copy. Only reactivate the
            # two system plans if they were disabled by an old seed routine.
            plan_defaults_applied = False
            changed_fields = []
            expected_duration = {"free": 18, "test-30": 1, "annual-panel": 12}.get(code, plan.duration_months)
            if plan.duration_months != expected_duration:
                plan.duration_months = expected_duration
                changed_fields.append("duration_months")
            if not plan.is_active:
                plan.is_active = True
                changed_fields.append("is_active")
            if changed_fields:
                plan.save(update_fields=changed_fields + ["updated_at"])
        selected_ids = []
        should_seed_plan_modules = created or not PlanModule.objects.filter(plan=plan).exists()
        if should_seed_plan_modules:
            for index, module_code in enumerate(module_codes):
                module = modules.get(module_code)
                if module:
                    selected_ids.append(module.id)
                    PlanModule.objects.update_or_create(
                        plan=plan,
                        module=module,
                        defaults={"included": True, "sort_order": index * 10},
                    )
            PlanModule.objects.filter(plan=plan).exclude(module_id__in=selected_ids).delete()
        plans.append(plan)
    return plans



def business_organization_for_user(user, organization_type: str | None = None, create_if_missing: bool = False):
    """Resolve the SaaS business owned by a professional account.

    This keeps supplier/warranty/courier catalogue and billing pages away from
    the current workshop tenant. Some legacy accounts only have an approved
    AccountProfile and no Organization yet; for catalogue access we can create
    the missing business shell safely.
    """
    if not getattr(user, "is_authenticated", False):
        return None
    profile = getattr(user, "saas_profile", None)
    role_to_org_type = {
        "supplier": Organization.TYPE_SUPPLIER,
        "workshop_owner": Organization.TYPE_WORKSHOP,
        "warranty_company": Organization.TYPE_WARRANTY,
        "courier": Organization.TYPE_COURIER,
    }
    target_type = organization_type or role_to_org_type.get(getattr(profile, "public_role", ""))
    supplier_profile = None
    if target_type == Organization.TYPE_SUPPLIER:
        try:
            from repairs.models import PartSeller
            supplier_profile = PartSeller.objects.filter(user=user, is_active=True).order_by("-updated_at", "-id").first()
        except Exception:
            supplier_profile = None
    if not target_type:
        return None
    if target_type == Organization.TYPE_SUPPLIER and not profile and not supplier_profile:
        return None
    live_statuses = ["pending", "trial", "active"]
    # Organization.owner is the authoritative business owner. Shared email
    # addresses and unrelated memberships must never claim another tenant.
    org = Organization.objects.filter(
        owner=user,
        organization_type=target_type,
        status__in=live_statuses,
    ).order_by("-updated_at", "-id").first()
    if org:
        return org

    # Backwards compatibility is limited to genuinely unowned organizations.
    legacy_membership = (
        OrganizationMembership.objects.select_related("organization")
        .filter(
            user=user,
            role="owner",
            status="active",
            organization__owner__isnull=True,
            organization__organization_type=target_type,
            organization__status__in=live_statuses,
        )
        .order_by("-is_primary", "-updated_at", "-id")
        .first()
    )
    if legacy_membership:
        org = legacy_membership.organization
        org.owner = user
        org.save(update_fields=["owner", "updated_at"])
        return org

    phone = (
        (getattr(profile, "phone", "") if profile else "")
        or getattr(supplier_profile, "phone", "")
        or getattr(user, "username", "")
    ).strip()
    if phone:
        unowned_by_phone = Organization.objects.filter(
            owner__isnull=True,
            phone=phone,
            organization_type=target_type,
            status__in=live_statuses,
        ).order_by("-updated_at", "-id")
        if unowned_by_phone.count() == 1:
            org = unowned_by_phone.first()
            org.owner = user
            org.save(update_fields=["owner", "updated_at"])
            OrganizationMembership.objects.update_or_create(
                organization=org,
                user=user,
                defaults={"role": "owner", "status": "active", "is_primary": True, "is_internal_account": False},
            )
            return org
    can_create = bool(create_if_missing and ((profile and profile.status == "active") or supplier_profile))
    if can_create:
        # Provisioning may be triggered by login and the background worker at
        # the same time. Lock the account profile and re-check before creating
        # a workspace so one account cannot receive two organizations.
        with transaction.atomic():
            type(user).objects.select_for_update().only("pk").get(pk=user.pk)
            if profile:
                profile = AccountProfile.objects.select_for_update().get(pk=profile.pk)
            org = Organization.objects.select_for_update().filter(
                owner=user,
                organization_type=target_type,
                status__in=live_statuses,
            ).order_by("-updated_at", "-id").first()
            if org:
                return org
            name = (getattr(profile, "organization_name", "") if profile else "") or getattr(supplier_profile, "name", "") or user.get_full_name() or user.username
            org = Organization.objects.create(
                name=name,
                slug=unique_org_slug(name),
                organization_type=target_type,
                owner=user,
                status="active",
                phone=(getattr(profile, "phone", "") if profile else "") or getattr(supplier_profile, "phone", "") or user.username,
                email=getattr(supplier_profile, "email", "") or getattr(user, "email", "") or "",
                province=(getattr(profile, "province", "") if profile else "") or getattr(supplier_profile, "province", "") or "",
                city=(getattr(profile, "city", "") if profile else "") or getattr(supplier_profile, "city", "") or "",
                address=(getattr(profile, "address", "") if profile else "") or getattr(supplier_profile, "address", "") or "",
                postal_code=getattr(profile, "postal_code", "") if profile else "",
                latitude=getattr(profile, "latitude", None) if profile else None,
                longitude=getattr(profile, "longitude", None) if profile else None,
            )
            OrganizationMembership.objects.update_or_create(
                organization=org,
                user=user,
                defaults={"role": "owner", "status": "active", "is_primary": True, "is_internal_account": False},
            )
            return org
    return None

def _expire_purchased_modules_for_panel_end(organization, *, now=None, source_subscription=None):
    """Hard-stop purchased add-ons when the base panel is no longer annual.

    A module may have its own future ``ends_at`` date, but commercial access is
    subordinate to the paid annual panel.  When that panel expires we end the
    module entitlement immediately instead of letting a stale module keep a
    paid feature open on the free plan.
    """
    if not organization:
        return 0
    now = now or timezone.now()
    rows = list(
        OrganizationModuleSubscription.objects.select_for_update()
        .filter(organization=organization, status="active")
        .select_related("module")
    )
    if not rows:
        return 0
    source_label = ""
    if source_subscription and getattr(source_subscription, "plan_id", None):
        source_label = source_subscription.plan.name or source_subscription.plan.code
    stamp = timezone.localtime(now).strftime("%Y-%m-%d %H:%M")
    for row in rows:
        previous_end = row.ends_at
        row.status = "expired"
        # Ending at panel expiry makes a later module repurchase start a fresh
        # entitlement instead of silently extending from unused old credit.
        row.ends_at = now
        detail = f"غیرفعال خودکار در {stamp} به دلیل پایان اعتبار پنل"
        if source_label:
            detail += f" {source_label}"
        if previous_end and previous_end > now:
            detail += f"؛ اعتبار قبلی ماژول تا {timezone.localtime(previous_end):%Y-%m-%d %H:%M} بود"
        row.note = "\n".join(part for part in [row.note, detail] if part)[-2000:]
        row.save(update_fields=["status", "ends_at", "note", "updated_at"])
    return len(rows)


def _fallback_to_free_after_panel_expiry(organization):
    """Expire an ended non-free panel, disable add-ons, and start free 18 months.

    This is deliberately idempotent and runs from subscription reads as a
    fail-safe, while the background worker also reconciles inactive accounts.
    A free plan is *not* endlessly renewed when its own 18-month term ends.
    """
    if not organization:
        return None
    now = timezone.now()
    with transaction.atomic():
        # Locking the organization serializes concurrent page requests and the
        # background reconciliation worker so only one fallback subscription is
        # created.
        locked_org = Organization.objects.select_for_update().get(pk=organization.pk)
        active = (
            Subscription.objects.select_for_update().select_related("plan")
            .filter(
                organization=locked_org,
                status__in=["trial", "active"],
                starts_at__lte=now,
                ends_at__gte=now,
            )
            .order_by("-ends_at", "-id")
            .first()
        )
        if active:
            return active

        latest = (
            Subscription.objects.select_for_update().select_related("plan")
            .filter(organization=locked_org)
            .order_by("-ends_at", "-id")
            .first()
        )
        if not latest or not latest.plan_id or latest.plan.code == "free" or latest.status == "cancelled":
            return None
        is_expired = latest.ends_at < now or latest.status == "expired"
        if not is_expired:
            return None

        if latest.status != "expired":
            latest.status = "expired"
            latest.save(update_fields=["status", "updated_at"])

        disabled_modules = _expire_purchased_modules_for_panel_end(
            locked_org, now=now, source_subscription=latest
        )

        plan = SubscriptionPlan.objects.filter(code="free", is_active=True).first()
        if not plan:
            plan = next((item for item in ensure_default_plans() if item.code == "free"), None)
        if not plan:
            return None
        # System policy: every paid/test panel expiry gets a fresh 18-month free
        # panel from the moment the transition is detected.  This also repairs
        # installations whose expiry worker was offline for a while.
        free_subscription = Subscription.objects.create(
            organization=locked_org,
            plan=plan,
            status="active",
            starts_at=now,
            ends_at=plan_ends_at(plan, starts_at=now),
            amount_toman=0,
            note=(
                f"تبدیل خودکار پلن {latest.plan.name} پایان‌یافته به پلن رایگان ۱۸ ماهه. "
                f"{disabled_modules} ماژول خریداری‌شده غیرفعال شد."
            ),
        )
        PlatformAuditLog.objects.create(
            action="platform_settings_updated",
            organization=locked_org,
            target_user=locked_org.owner,
            description=(
                f"پایان پلن {latest.plan.name}: انتقال خودکار به رایگان ۱۸ ماهه و "
                f"غیرفعال‌سازی {disabled_modules} ماژول خریداری‌شده."
            ),
            metadata={
                "event": "panel_expired_to_free",
                "expired_subscription_id": latest.pk,
                "free_subscription_id": free_subscription.pk,
                "disabled_module_count": disabled_modules,
            },
        )
        return free_subscription


def active_subscription_for(organization):
    if not organization:
        return None
    now = timezone.now()
    active = organization.subscriptions.select_related("plan").filter(
        status__in=["trial", "active"], starts_at__lte=now, ends_at__gte=now
    ).order_by("-ends_at", "-id").first()
    if active:
        return active
    return _fallback_to_free_after_panel_expiry(organization)


def reconcile_subscription_entitlements(organization):
    """Normalize panel/module commercial state for one organization.

    The access resolver already fails closed, but this routine also persists the
    correct module status for support/admin screens and is safe to run hourly.
    """
    if not organization:
        return {"subscription": None, "disabled_modules": 0}
    active = active_subscription_for(organization)
    disabled = 0
    if not active or not active.plan_id or active.plan.code != "annual-panel":
        with transaction.atomic():
            locked_org = Organization.objects.select_for_update().get(pk=organization.pk)
            # The fallback path may already have expired these rows; this second
            # pass repairs historical dirty data where a free plan and active
            # purchased modules co-existed.
            disabled = _expire_purchased_modules_for_panel_end(
                locked_org, now=timezone.now(), source_subscription=active
            )
    return {"subscription": active, "disabled_modules": disabled}


def latest_subscription_for(organization):
    if not organization:
        return None
    return organization.subscriptions.select_related("plan").order_by("-ends_at", "-id").first()


def subscription_state_for(organization):
    """Single SaaS billing source for panel expiry, plan and SMS allowance.

    Workshop tenant/profile data must not own these commercial values. The
    active SaaS subscription controls panel validity and the plan SMS quota.
    When there is no active subscription we still expose the latest subscription
    for support-facing diagnostics.
    """
    active = active_subscription_for(organization)
    latest = active or latest_subscription_for(organization)
    plan = active.plan if active and active.plan_id else (latest.plan if latest and latest.plan_id else None)
    expires_at = active.ends_at if active else (latest.ends_at if latest else None)
    days_left = None
    if active and expires_at:
        days_left = max((timezone.localdate(expires_at) - timezone.localdate()).days, 0)
    sms_quota = int(getattr(plan, "sms_quota", 0) or 0)
    plan_code = getattr(plan, "code", "") if plan else ""
    is_free_plan = bool(plan_code == "free")
    is_test_plan = bool(plan_code == "test-30")
    sms_wallet_enabled = bool(active and plan and plan_code in {"test-30", "annual-panel"})
    can_purchase_modules = bool(active and plan_code == "annual-panel")
    sms_credit_balance = (
        Decimal(getattr(organization, "sms_credit_balance_toman", 0) or 0)
        if organization and sms_wallet_enabled
        else Decimal("0")
    )
    return {
        "subscription": active,
        "latest_subscription": latest,
        "plan": plan,
        "plan_name": getattr(plan, "name", "") or "بدون اشتراک",
        "is_active": bool(active),
        "status": getattr(active or latest, "status", "none"),
        "status_label": (active or latest).get_status_display() if (active or latest) else "بدون اشتراک فعال",
        "panel_expires_at": expires_at,
        "days_left": days_left,
        "expires_soon": days_left is not None and days_left <= 7,
        "sms_quota": sms_quota if sms_wallet_enabled else 0,
        "sms_credit_balance": sms_credit_balance,
        "sms_credit_unit": "تومان",
        "is_free_plan": is_free_plan,
        "is_test_plan": is_test_plan,
        "can_purchase_modules": can_purchase_modules,
        "sms_wallet_enabled": sms_wallet_enabled,
    }


def active_module_codes_for(organization):
    subscription = active_subscription_for(organization)
    included = set()
    if organization and getattr(organization, "organization_type", "") == Organization.TYPE_WARRANTY:
        included.update({"warranty", "inventory", "accounting"})
    if subscription:
        included.update(
            PlanModule.objects.filter(plan=subscription.plan, included=True, module__is_active=True)
            .exclude(module__code="iranfixit-migration")
            .values_list("module__code", flat=True)
        )
    # Purchased add-ons are subordinate to the annual base panel.  Never grant
    # them from their own end date alone: immediately after panel expiry the
    # resolver must fail closed even before the hourly reconciliation pass.
    if subscription and subscription.plan_id and subscription.plan.code == "annual-panel":
        purchased = OrganizationModuleSubscription.objects.filter(
            organization=organization, status="active", module__is_active=True
        ).filter(Q(ends_at__isnull=True) | Q(ends_at__gte=timezone.now())).values_list("module__code", flat=True)
        included.update(purchased)
    return included


def has_module_access(organization, code: str) -> bool:
    return code in active_module_codes_for(organization)


def repair_acceptance_limit_state(organization, *, requested_count=1, lock=False):
    subscription = active_subscription_for(organization)
    if not subscription:
        return {"allowed": False, "limit": 0, "used": 0, "remaining": 0, "requested": max(int(requested_count or 1), 1), "plan": None}
    requested_count = max(int(requested_count or 1), 1)
    if lock and connection.in_atomic_block:
        # Serialize batch acceptances per workshop. Counting then creating N
        # Repair rows without this lock lets parallel requests exceed the cap.
        with public_schema_context():
            Organization.objects.select_for_update().filter(pk=organization.pk).only("pk").first()
    limit = int(subscription.plan.max_repairs_per_month or 0)
    if limit <= 0:
        return {"allowed": True, "limit": 0, "used": 0, "remaining": None, "requested": requested_count, "plan": subscription.plan}
    today = timezone.localdate()
    start = today.replace(day=1)
    try:
        from repairs.models import Repair
        used = Repair.objects.filter(organization=organization, created_at__date__gte=start).count()
    except Exception:
        used = 0
    remaining = max(limit - used, 0)
    return {"allowed": used + requested_count <= limit, "limit": limit, "used": used, "remaining": remaining, "requested": requested_count, "plan": subscription.plan}

BUSINESS_PROVISIONING_ROLES = {"workshop_owner", "supplier", "warranty_company", "courier"}

def provisioning_state(profile: AccountProfile) -> str:
    return str((profile.metadata or {}).get("provisioning_state") or "ready")


def _append_provisioning_attempt(metadata, *, attempt, started_at, finished_at, outcome,
                                 duration_ms, organization_id=None, error_type=None):
    """Keep a small, PII-free timing history for tenant provisioning attempts."""
    history = metadata.get("provisioning_attempt_history")
    if not isinstance(history, list):
        history = []
    requested_at = metadata.get("provisioning_requested_at")
    queue_wait_ms = None
    if requested_at:
        try:
            requested = datetime.fromisoformat(str(requested_at))
            queue_wait_ms = max(0, int((started_at - requested).total_seconds() * 1000))
        except (TypeError, ValueError):
            pass
    entry = {
        "attempt": int(attempt),
        "requested_at": requested_at,
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "queue_wait_ms": queue_wait_ms,
        "duration_ms": max(0, int(duration_ms)),
        "outcome": outcome,
    }
    if organization_id is not None:
        entry["organization_id"] = organization_id
    if error_type:
        entry["error_type"] = str(error_type)[:120]
    history.append(entry)
    metadata["provisioning_attempt_history"] = history[-5:]
    return metadata["provisioning_attempt_history"][-1]

def role_home_url(user) -> str:
    if getattr(user, "is_superuser", False):
        return "/saas-admin/"
    profile = getattr(user, "saas_profile", None)
    if not profile:
        return "/account/"
    if profile.status != "active":
        return "/account/status/"
    if profile.public_role in BUSINESS_PROVISIONING_ROLES:
        # Metadata alone is not enough to prove that a business account is
        # usable. Older/partial registrations can say `ready` while the
        # Organization or owner membership is missing. Route those accounts
        # through account_status where the idempotent provisioning self-heal
        # can repair the workspace instead of sending them to a broken panel.
        if provisioning_state(profile) != "ready":
            return "/account/status/"
        target_type = _organization_type_for_role(profile.public_role)
        organization = business_organization_for_user(
            user, target_type, create_if_missing=False
        ) if target_type else None
        if organization is None:
            return "/account/status/"
        if not OrganizationMembership.objects.filter(
            organization=organization, user=user, status="active", role="owner"
        ).exists():
            return "/account/status/"
    if profile.public_role in {"individual", "technician"}:
        return "/account/"
    if profile.public_role == "supplier":
        return "/repairs/parts-market/"
    if profile.public_role == "warranty_company":
        return "/repairs/warranties/"
    membership = user.organization_memberships.filter(status="active", organization__status__in=["trial", "active"]).order_by("-is_primary", "id").first()
    if membership:
        return "/panel/"
    return "/account/"


def _organization_type_for_role(role: str) -> str | None:
    return {
        "workshop_owner": Organization.TYPE_WORKSHOP,
        "supplier": Organization.TYPE_SUPPLIER,
        "warranty_company": Organization.TYPE_WARRANTY,
        "courier": Organization.TYPE_COURIER,
    }.get(role)


def activate_profile_without_blocking(profile: AccountProfile, approved_by=None, ip_address=None):
    """Activate an account immediately and queue expensive tenant creation."""
    org_type = _organization_type_for_role(profile.public_role)
    if not org_type:
        return approve_profile(profile, approved_by=approved_by, ip_address=ip_address)
    metadata = dict(profile.metadata or {})
    metadata.update({
        "provisioning_state": "pending",
        "provisioning_requested_at": timezone.now().isoformat(),
        "provisioning_attempts": 0,
        "provisioning_error": "",
    })
    with transaction.atomic():
        profile.status = "active"
        profile.approved_by = approved_by
        profile.approved_at = timezone.now()
        profile.metadata = metadata
        profile.save(update_fields=["status", "approved_by", "approved_at", "metadata", "updated_at"])
        group_name = ROLE_GROUP_MAP.get(profile.public_role)
        if group_name:
            group, _ = Group.objects.get_or_create(name=group_name)
            profile.user.groups.add(group)
        PlatformAuditLog.objects.create(
            actor=approved_by, action="registration_approved", target_user=profile.user,
            description=f"حساب {profile.get_public_role_display()} فعال و آماده‌سازی فضای کاری در صف قرار گرفت.",
            ip_address=ip_address,
        )
    return None



def queue_completed_registration_sms(limit: int = 100):
    """Queue one registration-complete SMS only after the account is usable."""
    from repairs.models import RepairNotification

    queued_profile_ids = []
    business_roles = tuple(BUSINESS_PROVISIONING_ROLES)
    with public_schema_context():
        eligible = AccountProfile.objects.filter(
            status="active",
            metadata__registration_source="public_web",
            metadata__registration_success_sms_required=True,
            metadata__registration_success_sms_queued__isnull=True,
        ).filter(
            Q(public_role__in=business_roles, metadata__provisioning_state="ready")
            | ~Q(public_role__in=business_roles)
        )
        candidate_ids = list(
            eligible.order_by("created_at").values_list("pk", flat=True)[: max(1, int(limit))]
        )

    for profile_id in candidate_ids:
        try:
            with public_schema_context(), transaction.atomic():
                profile = (
                    AccountProfile.objects.select_related("user")
                    .select_for_update(skip_locked=connection.vendor == "postgresql", of=("self",))
                    .filter(pk=profile_id, status="active")
                    .first()
                )
                if not profile:
                    continue
                metadata = dict(profile.metadata or {})
                if (
                    metadata.get("registration_source") != "public_web"
                    or not metadata.get("registration_success_sms_required")
                    or metadata.get("registration_success_sms_queued")
                ):
                    continue
                if (
                    profile.public_role in BUSINESS_PROVISIONING_ROLES
                    and provisioning_state(profile) != "ready"
                ):
                    continue

                organization_type = _organization_type_for_role(profile.public_role)
                if organization_type:
                    organization = Organization.objects.filter(
                        owner_id=profile.user_id,
                        organization_type=organization_type,
                        status__in=["trial", "active"],
                    ).order_by("-id").first()
                else:
                    organization = (
                        Organization.objects.filter(is_default=True, status__in=["trial", "active"]).first()
                        or Organization.objects.filter(status__in=["trial", "active"]).order_by("id").first()
                    )
                if not organization or not organization.schema_name or not profile.phone:
                    continue

                with tenant_schema_context(organization.schema_name):
                    notification = RepairNotification.all_objects.filter(
                        organization_id=organization.pk,
                        repair=None,
                        channel="sms",
                        recipient=profile.phone,
                        template_code="registration_success",
                    ).order_by("id").first()
                    if notification is None:
                        notification = RepairNotification.all_objects.create(
                            organization=organization,
                            repair=None,
                            kind="custom_sms",
                            channel="sms",
                            recipient=profile.phone,
                            message="ثبت‌نام شما در ایران فیکسیت با موفقیت انجام شد.\niranfixit.ir",
                            template_code="registration_success",
                            send_mode="text",
                            delivery_status="queued",
                            is_sent=False,
                        )
                metadata["registration_success_sms_queued"] = True
                metadata["registration_success_sms_queued_at"] = timezone.now().isoformat()
                metadata["registration_success_sms_notification_id"] = notification.pk
                profile.metadata = metadata
                profile.save(update_fields=["metadata", "updated_at"])
                queued_profile_ids.append(profile.pk)
        except Exception:
            logger.exception(
                "Could not queue registration success SMS",
                extra={"profile_id": profile_id},
            )
    return queued_profile_ids


def process_pending_profile_provisioning(limit: int = 20):
    """Provision queued tenant schemas outside HTTP requests with durable claims."""
    processed = []
    limit = max(1, int(limit))
    now = timezone.now()
    stale_cutoff = (now - timedelta(minutes=30)).isoformat()
    max_attempts = 3
    retryable_attempts = (
        Q(metadata__provisioning_attempts__lt=max_attempts)
        | Q(metadata__provisioning_attempts__isnull=True)
    )
    eligible_states = (
        Q(metadata__provisioning_state="pending")
        | (Q(metadata__provisioning_state="failed") & retryable_attempts)
        | (
            Q(
                metadata__provisioning_state="processing",
                metadata__provisioning_started_at__lt=stale_cutoff,
            )
            & retryable_attempts
        )
    )
    with public_schema_context():
        candidate_ids = list(
            AccountProfile.objects.filter(status="active")
            .filter(eligible_states)
            .order_by("created_at")
            .values_list("pk", flat=True)[:limit]
        )

    for profile_id in candidate_ids:
        with public_schema_context(), transaction.atomic():
            profile = (
                AccountProfile.objects.select_related("user", "approved_by")
                .select_for_update(skip_locked=connection.vendor == "postgresql", of=("self",))
                .filter(pk=profile_id, status="active")
                .first()
            )
            if not profile:
                continue
            metadata = dict(profile.metadata or {})
            state = provisioning_state(profile)
            attempts = int(metadata.get("provisioning_attempts") or 0)
            started_at = str(metadata.get("provisioning_started_at") or "")
            stale_processing = state == "processing" and (
                not started_at or started_at < stale_cutoff
            )
            claimable = (
                state == "pending"
                or (state == "failed" and attempts < max_attempts)
                or (stale_processing and attempts < max_attempts)
            )
            if not claimable:
                continue
            if attempts >= max_attempts:
                metadata.update({
                    "provisioning_state": "failed",
                    "provisioning_error": "retry_limit_reached",
                    "provisioning_finished_at": timezone.now().isoformat(),
                })
                profile.metadata = metadata
                profile.save(update_fields=["metadata", "updated_at"])
                continue
            attempts += 1
            attempt_started_at = timezone.now()
            metadata.update({
                "provisioning_state": "processing",
                "provisioning_started_at": attempt_started_at.isoformat(),
                "provisioning_attempts": attempts,
                "provisioning_error": "",
            })
            profile.metadata = metadata
            profile.save(update_fields=["metadata", "updated_at"])

        attempt_clock = monotonic()
        logger.info(
            "Tenant provisioning attempt started profile_id=%s attempt=%s stage=approve_profile",
            profile_id,
            attempts,
            extra={"profile_id": profile_id, "attempt": attempts, "stage": "approve_profile"},
        )
        try:
            organization = approve_profile(profile, approved_by=profile.approved_by)
        except Exception as exc:
            finished_at = timezone.now()
            duration_ms = int((monotonic() - attempt_clock) * 1000)
            logger.exception(
                "Tenant provisioning attempt failed profile_id=%s attempt=%s stage=approve_profile duration_ms=%s",
                profile_id,
                attempts,
                duration_ms,
                extra={
                    "profile_id": profile_id,
                    "attempt": attempts,
                    "stage": "approve_profile",
                    "duration_ms": duration_ms,
                },
            )
            with public_schema_context(), transaction.atomic():
                current = AccountProfile.objects.select_for_update().filter(pk=profile_id).first()
                if current:
                    metadata = dict(current.metadata or {})
                    _append_provisioning_attempt(
                        metadata,
                        attempt=attempts,
                        started_at=attempt_started_at,
                        finished_at=finished_at,
                        outcome="failed",
                        duration_ms=duration_ms,
                        error_type=type(exc).__name__,
                    )
                    metadata.update({
                        "provisioning_state": "failed",
                        "provisioning_error": str(exc)[:1500],
                        "provisioning_finished_at": finished_at.isoformat(),
                    })
                    current.metadata = metadata
                    current.save(update_fields=["metadata", "updated_at"])
            processed.append((profile_id, False, str(exc)))
        else:
            finished_at = timezone.now()
            duration_ms = int((monotonic() - attempt_clock) * 1000)
            logger.info(
                "Tenant provisioning attempt completed profile_id=%s attempt=%s org_id=%s stage=approve_profile duration_ms=%s",
                profile_id,
                attempts,
                getattr(organization, "pk", None),
                duration_ms,
                extra={
                    "profile_id": profile_id,
                    "attempt": attempts,
                    "organization_id": getattr(organization, "pk", None),
                    "stage": "approve_profile",
                    "duration_ms": duration_ms,
                },
            )
            with public_schema_context(), transaction.atomic():
                current = AccountProfile.objects.select_for_update().filter(pk=profile_id).first()
                if current:
                    metadata = dict(current.metadata or {})
                    _append_provisioning_attempt(
                        metadata,
                        attempt=attempts,
                        started_at=attempt_started_at,
                        finished_at=finished_at,
                        outcome="ready",
                        duration_ms=duration_ms,
                        organization_id=getattr(organization, "pk", None),
                    )
                    metadata.update({
                        "provisioning_state": "ready",
                        "provisioning_error": "",
                        "provisioning_finished_at": finished_at.isoformat(),
                        "organization_id": getattr(organization, "pk", None),
                    })
                    current.metadata = metadata
                    current.save(update_fields=["metadata", "updated_at"])
            processed.append((profile_id, True, ""))

    # Also covers individual accounts (which have no tenant migration) and
    # retries SMS queueing if an outbox/database write failed on an earlier pass.
    queue_completed_registration_sms(limit=max(limit * 10, 50))
    return processed


def approve_profile(profile: AccountProfile, approved_by=None, ip_address=None):
    organization = None
    org_type = _organization_type_for_role(profile.public_role)
    with transaction.atomic():
        profile = AccountProfile.objects.select_for_update().select_related("user").get(pk=profile.pk)
        profile.approve(approved_by=approved_by)
        group_name = ROLE_GROUP_MAP.get(profile.public_role)
        if group_name:
            group, _ = Group.objects.get_or_create(name=group_name)
            profile.user.groups.add(group)

        if org_type:
            organization_name = profile.organization_name or profile.full_name
            organization = Organization.objects.filter(
                owner=profile.user,
                organization_type=org_type,
                status__in=["pending", "trial", "active"],
            ).first()
            if not organization:
                organization_create_clock = monotonic()
                logger.info(
                    "Tenant organization/schema creation started profile_id=%s stage=organization_create_schema",
                    profile.pk,
                    extra={"profile_id": profile.pk, "stage": "organization_create_schema"},
                )
                organization = Organization.objects.create(
                    name=organization_name,
                    slug=unique_org_slug(organization_name),
                    organization_type=org_type,
                    owner=profile.user,
                    status="trial" if org_type == Organization.TYPE_WORKSHOP else "active",
                    phone=profile.phone,
                    email=profile.user.email,
                    national_id=profile.national_code,
                    license_number=profile.license_number,
                    province=profile.province,
                    city=profile.city,
                    address=profile.address,
                    postal_code=profile.postal_code,
                    latitude=profile.latitude,
                    longitude=profile.longitude,
                )
                logger.info(
                    "Tenant organization/schema creation completed profile_id=%s org_id=%s stage=organization_create_schema duration_ms=%s",
                    profile.pk,
                    organization.pk,
                    int((monotonic() - organization_create_clock) * 1000),
                    extra={
                        "profile_id": profile.pk,
                        "organization_id": organization.pk,
                        "stage": "organization_create_schema",
                        "duration_ms": int((monotonic() - organization_create_clock) * 1000),
                    },
                )
            if org_type in {Organization.TYPE_WORKSHOP, Organization.TYPE_SUPPLIER, Organization.TYPE_WARRANTY, Organization.TYPE_COURIER}:
                OrganizationMembership.objects.update_or_create(
                    organization=organization,
                    user=profile.user,
                    defaults={"role": "owner", "status": "active", "is_primary": True, "is_internal_account": False, "created_by": approved_by},
                )
            if org_type == Organization.TYPE_WORKSHOP:
                plans = ensure_default_plans()
                plan = next((p for p in plans if p.code == "test-30"), plans[0])
                subscription, created = Subscription.objects.get_or_create(
                    organization=organization,
                    status="trial",
                    defaults={
                        "plan": plan,
                        "starts_at": timezone.now(),
                        "ends_at": timezone.now() + timedelta(days=30),
                        "amount_toman": 0,
                        "note": "پلن تست ۳۰ روزه با تمام ماژول‌ها و ۵ هزار تومان اعتبار پیامک.",
                    },
                )
                if created and Decimal(organization.sms_credit_balance_toman or 0) < Decimal("5000"):
                    organization.sms_credit_balance_toman = Decimal("5000")
                    organization.save(update_fields=["sms_credit_balance_toman", "updated_at"])

        PlatformAuditLog.objects.create(
            actor=approved_by,
            action="registration_approved",
            organization=organization,
            target_user=profile.user,
            description=f"ثبت‌نام {profile.get_public_role_display()} تأیید شد.",
            ip_address=ip_address,
        )

    tenant_bootstrap_clock = monotonic()
    logger.info(
        "Tenant operational profile bootstrap started profile_id=%s org_id=%s stage=tenant_profile_bootstrap",
        profile.pk,
        getattr(organization, "pk", None),
        extra={
            "profile_id": profile.pk,
            "organization_id": getattr(organization, "pk", None),
            "stage": "tenant_profile_bootstrap",
        },
    )
    _ensure_tenant_side_profile(profile, organization, org_type)
    logger.info(
        "Tenant operational profile bootstrap completed profile_id=%s org_id=%s stage=tenant_profile_bootstrap duration_ms=%s",
        profile.pk,
        getattr(organization, "pk", None),
        int((monotonic() - tenant_bootstrap_clock) * 1000),
        extra={
            "profile_id": profile.pk,
            "organization_id": getattr(organization, "pk", None),
            "stage": "tenant_profile_bootstrap",
            "duration_ms": int((monotonic() - tenant_bootstrap_clock) * 1000),
        },
    )
    metadata = dict(profile.metadata or {})
    metadata.update({"provisioning_state": "ready", "provisioning_error": "", "organization_id": getattr(organization, "pk", None), "provisioning_finished_at": timezone.now().isoformat()})
    AccountProfile.objects.filter(pk=profile.pk).update(metadata=metadata)
    profile.metadata = metadata
    return organization


def _ensure_tenant_side_profile(profile: AccountProfile, organization: Organization | None, org_type: str | None) -> None:
    if not organization or not getattr(organization, "schema_name", ""):
        return
    schema_context = None
    if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.vendor == "postgresql" and hasattr(connection, "tenant"):
        try:
            from django_tenants.utils import schema_context
        except Exception:
            schema_context = None

    def write_tenant_records():
        if org_type == Organization.TYPE_WORKSHOP:
            from repairs.models import WorkshopProfile
            from technicians.models import Technician

            workshop, _ = WorkshopProfile.all_objects.get_or_create(
                organization=organization,
                defaults={
                    "name": organization.name,
                    "brand_name": organization.name,
                    "owner_name": profile.full_name,
                    "mobile": profile.phone,
                    "email": profile.user.email,
                    "province": profile.province,
                    "city": profile.city,
                    "address": profile.address,
                    "address_from_map": profile.address,
                    "map_lat": profile.latitude,
                    "map_lng": profile.longitude,
                    "national_id": profile.national_code,
                    "license_number": profile.license_number,
                },
            )
            Technician.all_objects.update_or_create(
                organization=organization,
                user=profile.user,
                defaults={
                    "name": workshop.owner_name or profile.full_name or profile.user.get_full_name() or profile.user.username,
                    "username": profile.user.username,
                    "skills": profile.expertise,
                    "phone": workshop.mobile or profile.phone,
                    "national_id": profile.national_code,
                    "email": profile.user.email,
                    "province": profile.province,
                    "city": profile.city,
                    "address": profile.address,
                    "latitude": profile.latitude,
                    "longitude": profile.longitude,
                    "status": "active",
                    "employment_type": "owner",
                    "note": "مالک تعمیرگاه و تعمیرکار اصلی مجموعه",
                },
            )
        elif org_type == Organization.TYPE_SUPPLIER:
            from repairs.models import PartSeller

            PartSeller.objects.update_or_create(
                user=profile.user,
                defaults={
                    "organization": organization,
                    "name": organization.name,
                    "phone": profile.phone,
                    "email": profile.user.email,
                    "province": profile.province,
                    "city": profile.city,
                    "country": "ایران",
                    "address": profile.address,
                    "latitude": profile.latitude,
                    "longitude": profile.longitude,
                    "is_active": True,
                },
            )

    if schema_context is not None:
        with schema_context(organization.schema_name):
            write_tenant_records()
    else:
        write_tenant_records()


def approve_profile_on_public_schema(profile: AccountProfile, approved_by=None, ip_address=None):
    public_schema = getattr(settings, "PUBLIC_SCHEMA_NAME", "public")
    current_schema = getattr(connection, "schema_name", public_schema)
    if current_schema and current_schema != public_schema:
        try:
            from django_tenants.utils import schema_context
        except ImportError:
            return approve_profile(profile, approved_by=approved_by, ip_address=ip_address)
        with schema_context(public_schema):
            public_profile = AccountProfile.objects.select_related("user").get(pk=profile.pk)
            return approve_profile(public_profile, approved_by=approved_by, ip_address=ip_address)
    return approve_profile(profile, approved_by=approved_by, ip_address=ip_address)


@transaction.atomic
def reject_profile(profile: AccountProfile, rejected_by=None, note="", ip_address=None):
    profile.status = "rejected"
    profile.verification_note = note
    profile.approved_by = rejected_by
    profile.approved_at = timezone.now()
    profile.save(update_fields=["status", "verification_note", "approved_by", "approved_at", "updated_at"])
    PlatformAuditLog.objects.create(
        actor=rejected_by,
        action="registration_rejected",
        target_user=profile.user,
        description=note or f"ثبت‌نام {profile.get_public_role_display()} رد شد.",
        ip_address=ip_address,
    )


def sync_membership_group(membership: OrganizationMembership):
    expected = INTERNAL_GROUP_MAP.get(membership.role)
    panel_groups = set(INTERNAL_GROUP_MAP.values())
    membership.user.groups.remove(*Group.objects.filter(name__in=panel_groups))
    if membership.status == "active" and expected:
        group, _ = Group.objects.get_or_create(name=expected)
        membership.user.groups.add(group)


def append_technician_relationship_alert(
    organization,
    *,
    event,
    message,
    actor=None,
    technician_user=None,
):
    """Persist relationship alerts strictly in the shared/public schema."""
    organization_id = (
        organization
        if isinstance(organization, int)
        else getattr(organization, "pk", None)
    )
    if not organization_id:
        return None
    payload = {
        "event": str(event or "technician_relationship"),
        "message": str(message or "").strip(),
        "created_at": timezone.now().isoformat(),
        "read": False,
        "actor_id": getattr(actor, "pk", None),
        "actor_name": (actor.get_full_name() or actor.username) if actor else "",
        "technician_user_id": getattr(technician_user, "pk", None),
        "technician_name": (
            technician_user.get_full_name() or technician_user.username
            if technician_user
            else ""
        ),
    }
    with public_schema_context(), transaction.atomic():
        public_organization = Organization.objects.select_for_update().only(
            "id", "metadata"
        ).get(pk=organization_id)
        metadata = dict(public_organization.metadata or {})
        alerts = list(metadata.get("technician_relationship_alerts") or [])
        alerts.append(payload)
        metadata["technician_relationship_alerts"] = alerts[-50:]
        # Never call TenantMixin.save() for a shared Organization while a
        # request is running inside a tenant schema.  django-tenants protects
        # against that and raises "Can't update tenant outside it's own
        # schema".  QuerySet.update() writes the shared row directly and keeps
        # this relationship audit independent from the active tenant context.
        Organization.objects.filter(pk=organization_id).update(
            metadata=metadata,
            updated_at=timezone.now(),
        )
        PlatformAuditLog.objects.create(
            actor_id=getattr(actor, "pk", None),
            action="staff_status_changed",
            organization_id=organization_id,
            target_user_id=getattr(technician_user, "pk", None),
            description=payload["message"],
            metadata={"event": payload["event"]},
        )
    return payload


def consume_technician_relationship_alerts(organization, limit=12):
    """Return unread relationship alerts and mark them in the public schema."""
    organization_id = getattr(organization, "pk", None)
    if not organization_id:
        return []
    with public_schema_context(), transaction.atomic():
        public_organization = Organization.objects.select_for_update().get(pk=organization_id)
        metadata = dict(public_organization.metadata or {})
        alerts = list(metadata.get("technician_relationship_alerts") or [])
        unread = [item for item in alerts if not item.get("read")]
        if unread:
            for item in alerts:
                item["read"] = True
            metadata["technician_relationship_alerts"] = alerts[-50:]
        Organization.objects.filter(pk=organization_id).update(
            metadata=metadata,
            updated_at=timezone.now(),
        )
    return list(reversed(unread[-limit:]))


def technician_membership_schema_names(organization_id, organization_schema=""):
    """Schemas that must expose one workshop technician relationship.

    Role subdomains use the controlled default operational schema with strict
    row-level organization scoping, while custom workshop domains use the
    workshop's own schema.  Keeping the lightweight Technician identity in both
    places prevents an accepted membership from disappearing from either UI.
    """
    with public_schema_context():
        default_schema = (
            Organization.objects.filter(is_default=True, status__in=["trial", "active"])
            .values_list("schema_name", flat=True)
            .first()
        )
        if not organization_schema:
            organization_schema = (
                Organization.objects.filter(pk=organization_id)
                .values_list("schema_name", flat=True)
                .first()
                or ""
            )
    candidates = list(dict.fromkeys(name for name in [default_schema, organization_schema] if name))
    if connection.vendor != "postgresql" or not candidates:
        return candidates
    # Legacy imports may leave an Organization pointing at an empty schema.
    # Write only to schemas that can actually hold Technician rows; the shared
    # operational schema remains the safe fallback until provisioning finishes.
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT table_schema
            FROM information_schema.tables
            WHERE table_name = 'technicians_technician'
              AND table_schema = ANY(%s)
            """,
            [candidates],
        )
        available = {row[0] for row in cursor.fetchall()}
    return [name for name in candidates if name in available]


def accepted_technician_membership_rows(organization_id):
    """Return external technician memberships backed by an accepted invitation."""
    if not organization_id:
        return []
    with public_schema_context():
        return list(
            OrganizationMembership.objects.filter(
                organization_id=organization_id,
                role="technician",
                status="active",
                is_internal_account=False,
                created_by_id__isnull=False,
                is_primary=False,
            ).values("id", "user_id")
        )


def active_internal_technician_membership_rows(organization_id):
    """Return active employees created as internal workshop technicians."""
    if not organization_id:
        return []
    with public_schema_context():
        return list(
            OrganizationMembership.objects.filter(
                organization_id=organization_id,
                role="technician",
                status="active",
                is_internal_account=True,
            ).values("id", "user_id")
        )


def reconcile_workshop_owner_technician(organization_id):
    """Synchronize the workshop's real owner identity into every operational schema."""
    with public_schema_context():
        organization = (
            Organization.objects.select_related("owner", "owner__saas_profile")
            .filter(
                pk=organization_id,
                organization_type=Organization.TYPE_WORKSHOP,
                owner_id__isnull=False,
            )
            .first()
        )
        if not organization:
            return {"ok": False, "status": "missing_workshop_owner"}

        owner = organization.owner
        profile = getattr(owner, "saas_profile", None)
        organization_schema = organization.schema_name
        snapshot = {
            "organization_id": organization.id,
            "organization_schema": organization_schema,
            "organization_phone": organization.phone or "",
            "organization_email": organization.email or "",
            "owner_id": owner.id,
            "username": owner.username,
            "user_name": owner.get_full_name() or "",
            "profile_name": getattr(profile, "full_name", "") or "",
            "profile_phone": getattr(profile, "phone", "") or "",
            "profile_national_id": getattr(profile, "national_code", "") or "",
            "profile_expertise": getattr(profile, "expertise", "") or "",
            "owner_email": owner.email or "",
        }

    schema_names = technician_membership_schema_names(
        organization_id, organization_schema
    )
    if not schema_names:
        return {"ok": False, "status": "missing_schema"}

    workshop_snapshot = {}
    if organization_schema in schema_names:
        from repairs.models import WorkshopProfile

        with tenant_schema_context(organization_schema):
            workshop = (
                WorkshopProfile.all_objects.filter(organization_id=organization_id)
                .only("owner_name", "mobile", "email")
                .first()
            )
            if workshop:
                workshop_snapshot = {
                    "owner_name": workshop.owner_name or "",
                    "mobile": workshop.mobile or "",
                    "email": workshop.email or "",
                }

    defaults = {
        "name": (
            workshop_snapshot.get("owner_name")
            or snapshot["user_name"]
            or snapshot["profile_name"]
            or snapshot["username"]
        ),
        "username": snapshot["username"],
        "skills": snapshot["profile_expertise"],
        "phone": (
            workshop_snapshot.get("mobile")
            or snapshot["profile_phone"]
            or snapshot["organization_phone"]
            or snapshot["username"]
        ),
        "national_id": snapshot["profile_national_id"],
        "email": (
            workshop_snapshot.get("email")
            or snapshot["owner_email"]
            or snapshot["organization_email"]
        ),
        "status": "active",
        "employment_type": "owner",
        "note": "مالک تعمیرگاه و تعمیرکار اصلی مجموعه",
    }
    from technicians.models import Technician

    created = updated = 0
    technician_ids = {}
    with transaction.atomic():
        for schema_name in schema_names:
            with tenant_schema_context(schema_name):
                technician, was_created = Technician.all_objects.update_or_create(
                    organization_id=organization_id,
                    user_id=snapshot["owner_id"],
                    defaults=defaults,
                )
                technician_ids[schema_name] = technician.id
                if was_created:
                    created += 1
                else:
                    updated += 1
    return {
        "ok": True,
        "status": "created" if created else "updated",
        "organization_id": organization_id,
        "user_id": snapshot["owner_id"],
        "created": created,
        "updated": updated,
        "technician_ids": technician_ids,
    }


def set_technician_membership_status(organization_id, user_id, status):
    """Apply active/inactive state to every operational representation."""
    schemas = technician_membership_schema_names(organization_id)
    from technicians.models import Technician

    updated = 0
    for schema_name in schemas:
        with tenant_schema_context(schema_name):
            updated += Technician.all_objects.filter(
                organization_id=organization_id,
                user_id=user_id,
            ).update(status=status, updated_at=timezone.now())
    return updated


def reconcile_technician_membership_record(membership_id, *, force_active=True):
    """Restore technician identities for one active shared membership.

    The membership itself lives in ``public``.  A role-based workshop hostname
    reads the default operational schema, while a custom workshop domain reads
    the workshop schema.  Older code wrote only the latter and therefore an
    accepted technician could be absent from the workshop list.  This routine
    reconciles both representations without changing historical repair rows.
    """

    with public_schema_context():
        membership = (
            OrganizationMembership.objects.select_related(
                "organization", "user", "user__saas_profile"
            )
            .filter(pk=membership_id, role="technician")
            .first()
        )
        if not membership:
            return {"ok": False, "status": "missing_membership"}
        if force_active and (
            membership.status != "active"
            or membership.created_by_id is None
            or membership.is_primary
        ):
            return {
                "ok": False,
                "status": "invitation_not_accepted",
                "organization_id": membership.organization_id,
                "user_id": membership.user_id,
            }

        organization_id = membership.organization_id
        organization_schema = membership.organization.schema_name
        user_id = membership.user_id
        user = membership.user
        profile = getattr(user, "saas_profile", None)
        full_name = getattr(profile, "full_name", "") or user.get_full_name() or user.username
        is_internal_technician = bool(membership.is_internal_account)
        defaults = {
            "name": full_name,
            "username": user.username,
            "skills": getattr(profile, "expertise", "") or "",
            "phone": getattr(profile, "phone", "") or "",
            "national_id": getattr(profile, "national_code", "") or "",
            "email": user.email or "",
            "province": getattr(profile, "province", "") or "",
            "city": getattr(profile, "city", "") or "",
            "address": getattr(profile, "address", "") or "",
            "latitude": getattr(profile, "latitude", None),
            "longitude": getattr(profile, "longitude", None),
            "employment_type": "inhouse" if is_internal_technician else "contractor",
        }
        if force_active or (is_internal_technician and membership.status == "active"):
            defaults["status"] = "active"

    schemas = technician_membership_schema_names(organization_id, organization_schema)
    if not schemas:
        return {
            "ok": False,
            "status": "missing_schema",
            "organization_id": organization_id,
            "user_id": user_id,
        }

    from technicians.models import Technician

    states = []
    technician_ids = {}
    # All tenant schemas are in the same PostgreSQL database, so one outer
    # transaction makes the reconciliation all-or-nothing across search paths.
    # If the second schema fails, the first schema is rolled back as well.
    with transaction.atomic():
        for schema_name in schemas:
            with tenant_schema_context(schema_name):
                technician = Technician.all_objects.filter(
                    organization_id=organization_id,
                    user_id=user_id,
                ).first()
                state = "existing"

                if technician is None:
                    identity_query = Q()
                    if defaults["username"]:
                        identity_query |= Q(username__iexact=defaults["username"])
                    if defaults["phone"]:
                        identity_query |= Q(phone=defaults["phone"])
                    if defaults["national_id"]:
                        identity_query |= Q(national_id=defaults["national_id"])
                    if identity_query:
                        technician = (
                            Technician.all_objects.filter(
                                organization_id=organization_id,
                                user_id__isnull=True,
                            )
                            .filter(identity_query)
                            .order_by("-updated_at", "-id")
                            .first()
                        )
                        if technician is not None:
                            technician.user_id = user_id
                            state = "relinked"

                if technician is None:
                    technician = Technician(organization_id=organization_id, user_id=user_id)
                    state = "created"

                changed_fields = []
                for field, value in defaults.items():
                    if value is None:
                        continue
                    if getattr(technician, field) != value:
                        setattr(technician, field, value)
                        changed_fields.append(field)

                if technician.pk:
                    if changed_fields:
                        technician.save(update_fields=changed_fields + ["updated_at"])
                else:
                    technician.save()

                states.append(state)
                technician_ids[schema_name] = technician.pk

    overall_state = "created" if "created" in states else ("relinked" if "relinked" in states else "existing")
    return {
        "ok": True,
        "status": overall_state,
        "technician_id": technician_ids.get(organization_schema) or next(iter(technician_ids.values())),
        "technician_ids": technician_ids,
        "organization_id": organization_id,
        "user_id": user_id,
        "schema_name": organization_schema,
        "schema_names": schemas,
    }
