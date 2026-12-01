def topbar_alerts(request):
    """Small, safe counters and workshop metadata for the topbar. Never block rendering if DB is unavailable."""
    user = getattr(request, "user", None)
    if (
        not getattr(user, "is_authenticated", False)
        or (
            getattr(user, "is_superuser", False)
            and not getattr(request, "session", {}).get("support_organization_id")
        )
    ):
        return {
            "topbar_courier_count": 0,
            "topbar_paid_count": 0,
            "topbar_online_unverified_count": 0,
            "topbar_outsource_invitation_count": 0,
            "topbar_workshop": None,
            "topbar_contact_phone": "",
            "topbar_sms_credit": 0,
            "topbar_sms_credit_unit": "",
            "topbar_sms_count": None,
            "topbar_sms_unit_price": 0,
            "topbar_sms_wallet_enabled": False,
            "topbar_panel_expires_at": "",
            "topbar_panel_days_left": None,
            "topbar_panel_remaining_percent": 0,
            "topbar_part_chat_count": 0,
            "topbar_part_chat_request_id": "",
            "topbar_part_chat_seller_id": "",
            "topbar_supplier_new_request_count": 0,
            "platform_part_chat_enabled": True,
        }
    try:
        from django.db.models import Count, Q
        from saas.services import business_organization_for_user, subscription_state_for
        from saas.models import Organization
        from .models import CustomerRepairRequest, OnlineRepairLead, PartRequest, PartRequestChatMessage, PartSeller, WorkshopProfile
        courier_summary = CustomerRepairRequest.objects.exclude(repair__status="delivered").aggregate(
            courier_count=Count(
                "id",
                filter=Q(courier_requested=True, courier_dispatched_at__isnull=True),
            ),
            paid_count=Count(
                "id",
                filter=Q(
                    courier_requested=True,
                    pickup_fee_payment_status="paid",
                    courier_dispatched_at__isnull=True,
                ),
            ),
        )
        courier_count = int(courier_summary.get("courier_count") or 0)
        paid_count = int(courier_summary.get("paid_count") or 0)
        online_unverified_count = OnlineRepairLead.objects.filter(status="otp_sent", secretary_followup_required=True).count()
        organization = getattr(request, "organization", None)
        profile = getattr(request.user, "saas_profile", None)
        if not getattr(request.user, "is_superuser", False) and (not organization or getattr(organization, "is_default", False)):
            role_map = {
                "workshop_owner": Organization.TYPE_WORKSHOP,
                "supplier": Organization.TYPE_SUPPLIER,
                "warranty_company": Organization.TYPE_WARRANTY,
                "courier": Organization.TYPE_COURIER,
            }
            target_type = role_map.get(getattr(profile, "public_role", ""))
            resolved_org = business_organization_for_user(request.user, target_type, create_if_missing=False) if target_type else None
            if not resolved_org:
                resolved_org = (
                    Organization.objects
                    .filter(owner=request.user, status="active")
                    .exclude(is_default=True)
                    .order_by("id")
                    .first()
                )
            if resolved_org:
                organization = resolved_org
                request.organization = resolved_org
        outsource_invitation_count = 0
        if getattr(organization, "organization_type", "") == Organization.TYPE_WORKSHOP:
            try:
                from saas.models import WorkshopOutsourcePartner
                from saas.services import public_schema_context
                with public_schema_context():
                    outsource_invitation_count = WorkshopOutsourcePartner.objects.filter(
                        target_organization_id=organization.pk, status="pending"
                    ).count()
            except Exception:
                outsource_invitation_count = 0
        seller = PartSeller.objects.filter(user=request.user, is_active=True).first()
        if (
            not getattr(request.user, "is_superuser", False)
            and (seller or getattr(profile, "public_role", "") == "supplier")
            and getattr(organization, "organization_type", None) != Organization.TYPE_SUPPLIER
        ):
            supplier_org = business_organization_for_user(request.user, Organization.TYPE_SUPPLIER, create_if_missing=False)
            if supplier_org:
                organization = supplier_org
                request.organization = supplier_org
        workshop = (
            organization
            if getattr(organization, "organization_type", "") == Organization.TYPE_SUPPLIER
            else WorkshopProfile.for_organization(organization)
        )
        contact_phone = (
            getattr(workshop, "support_phone", "")
            or getattr(workshop, "mobile", "")
            or getattr(workshop, "phone", "")
            or ""
        )
        subscription_cache = getattr(request, "_iranfixit_subscription_states", {})
        subscription_key = int(getattr(organization, "pk", 0) or 0)
        subscription_state = subscription_cache.get(subscription_key)
        if subscription_state is None:
            subscription_state = subscription_state_for(organization)
            subscription_cache[subscription_key] = subscription_state
            request._iranfixit_subscription_states = subscription_cache
        sms_unit_price = 0
        sms_count = None
        if subscription_state.get("sms_wallet_enabled"):
            try:
                from django.core.cache import cache
                from decimal import Decimal, ROUND_FLOOR
                unit_price = cache.get("platform_sms_unit_price_toman_v1")
                if unit_price is None:
                    from .models import SmsProviderSetting
                    unit_price = SmsProviderSetting.current().sms_unit_price_toman
                    cache.set("platform_sms_unit_price_toman_v1", str(unit_price or 0), 180)
                sms_unit_price = Decimal(str(unit_price or 0))
                if sms_unit_price > 0:
                    sms_count = int((Decimal(subscription_state["sms_credit_balance"]) / sms_unit_price).to_integral_value(rounding=ROUND_FLOOR))
            except Exception:
                sms_unit_price = 0
                sms_count = None
        subscription = subscription_state.get("subscription") or subscription_state.get("latest_subscription")
        days_left = subscription_state.get("days_left")
        remaining_percent = 0
        if subscription and subscription.starts_at and subscription.ends_at and days_left is not None:
            total_days = max((subscription.ends_at.date() - subscription.starts_at.date()).days, 1)
            remaining_percent = max(0, min(100, round((days_left / total_days) * 100)))
        from datetime import timedelta
        from django.utils import timezone

        recent_cutoff = timezone.now() - timedelta(hours=24)
        from .part_chat import platform_part_chat_enabled, unread_part_chat_summary

        chat_enabled = platform_part_chat_enabled()
        part_chat_count, part_chat_request_id, part_chat_seller_id = unread_part_chat_summary(request.user) if chat_enabled else (0, "", "")
        supplier_new_request_count = 0
        if seller:
            supplier_new_request_count = PartRequest.objects.filter(
                status__in=["open", "quoted"],
                created_at__gte=recent_cutoff,
            ).count()
        return {
            "topbar_courier_count": courier_count,
            "topbar_paid_count": paid_count,
            "topbar_online_unverified_count": online_unverified_count,
            "topbar_outsource_invitation_count": outsource_invitation_count,
            "topbar_workshop": workshop,
            "topbar_contact_phone": contact_phone,
            "topbar_sms_credit": subscription_state["sms_credit_balance"],
            "topbar_sms_credit_unit": subscription_state["sms_credit_unit"],
            "topbar_sms_count": sms_count,
            "topbar_sms_unit_price": sms_unit_price,
            "topbar_sms_wallet_enabled": subscription_state.get("sms_wallet_enabled", False),
            "topbar_panel_expires_at": subscription_state["panel_expires_at"],
            "topbar_panel_days_left": days_left,
            "topbar_panel_remaining_percent": remaining_percent,
            "topbar_part_chat_count": part_chat_count,
            "topbar_part_chat_request_id": part_chat_request_id,
            "topbar_part_chat_seller_id": part_chat_seller_id,
            "topbar_supplier_new_request_count": supplier_new_request_count,
            "platform_part_chat_enabled": chat_enabled,
        }
    except Exception:
        return {
            "topbar_courier_count": 0,
            "topbar_paid_count": 0,
            "topbar_online_unverified_count": 0,
            "topbar_outsource_invitation_count": 0,
            "topbar_workshop": None,
            "topbar_contact_phone": "",
            "topbar_sms_credit": 0,
            "topbar_sms_credit_unit": "",
            "topbar_sms_count": None,
            "topbar_sms_unit_price": 0,
            "topbar_sms_wallet_enabled": False,
            "topbar_panel_expires_at": "",
            "topbar_panel_days_left": None,
            "topbar_panel_remaining_percent": 0,
            "topbar_part_chat_count": 0,
            "topbar_part_chat_request_id": "",
            "topbar_part_chat_seller_id": "",
            "topbar_supplier_new_request_count": 0,
            "platform_part_chat_enabled": True,
        }


def contextual_help(request):
    """Return task-oriented help for the current resolved panel page."""
    if not getattr(getattr(request, "user", None), "is_authenticated", False):
        return {"page_help": None}
    try:
        from .help_content import DEFAULT_HELP, HELP_ALIASES, HELP_TOPICS
        match = getattr(request, "resolver_match", None)
        app_name = getattr(match, "app_name", "") or ""
        url_name = getattr(match, "url_name", "") or ""
        key = f"{app_name}:{url_name}" if app_name else url_name
        topic = HELP_TOPICS.get(key)
        if topic is None and key in HELP_ALIASES:
            topic = HELP_TOPICS.get(HELP_ALIASES[key])
        if topic is None and app_name == "billing":
            topic = HELP_TOPICS.get("billing:dashboard")
        if topic is None and app_name in {"repairs", "billing"}:
            topic = DEFAULT_HELP
        if topic is None and app_name == "saas" and not getattr(request.user, "is_superuser", False):
            topic = DEFAULT_HELP
        return {"page_help": topic, "page_help_key": key}
    except Exception:
        return {"page_help": None}


def inventory_price_privacy(request):
    """Hide tenant inventory prices from platform admins unless explicitly granted."""
    user = getattr(request, "user", None)
    if not user or not getattr(user, "is_authenticated", False):
        return {"can_view_inventory_prices": False}
    if not getattr(user, "is_superuser", False):
        return {"can_view_inventory_prices": True}
    try:
        from saas.models import AccountProfile

        allowed = AccountProfile.objects.filter(
            user=user,
            can_view_private_inventory_prices=True,
        ).exists()
    except Exception:
        allowed = False
    return {"can_view_inventory_prices": allowed}


def platform_announcements(request):
    user = getattr(request, "user", None)
    if not user or not getattr(user, "is_authenticated", False) or getattr(user, "is_superuser", False):
        return {"platform_popup_announcements": []}
    try:
        from django.db.models import Q
        from django.utils import timezone
        from saas.models import PlatformAnnouncement
        from saas.services import public_schema_context

        profile = getattr(user, "saas_profile", None)
        audience = "superadmin" if user.is_superuser else (getattr(profile, "public_role", "") or "staff")
        organization = getattr(request, "organization", None)
        now = timezone.now()
        dismissed_session_ids = [
            int(value) for value in request.session.get("dismissed_platform_announcements", [])
            if str(value).isdigit()
        ]
        with public_schema_context():
            rows = list(
                PlatformAnnouncement.objects.filter(is_active=True, starts_at__lte=now)
                .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=now))
                .filter(audience__in=["all", audience])
                .filter(Q(organization__isnull=True) | Q(organization_id=getattr(organization, "id", None)))
                .exclude(pk__in=dismissed_session_ids)
                .exclude(dismissals__user_id=user.pk)
                .order_by("-priority", "-starts_at")[:3]
            )
        return {"platform_popup_announcements": rows}
    except Exception:
        return {"platform_popup_announcements": []}
