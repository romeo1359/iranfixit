"""Public home, theft reporting, workshop discovery, and SEO endpoints.

Generated from the former monolithic ``repairs.views`` module.
"""

from .view_support import *
from .imei_views import *
from .imei_views import _anonymized_imei_history_payload
from saas.models import PlatformDashboardSnapshot, TheftRewardEscrow
from django.db import OperationalError, ProgrammingError
from billing.gateways import zarinpal_interstitial_url
from .models import Repair, WorkshopProfile
import re


@require_GET
def public_tracking_hub(request):
    """Send a code to one of the fixed public tracking flows.

    This dispatcher never returns case data itself; each destination retains
    its own authorization and privacy controls.
    """
    kind = (request.GET.get("kind") or "repair").strip().lower()
    raw_code = normalize_digits(request.GET.get("code") or "").strip().upper()
    error = ""
    if raw_code:
        if kind == "theft":
            code = re.sub(r"[^A-Z0-9-]", "", raw_code)[:32]
            if 6 <= len(code) <= 32:
                return redirect("public_theft_tracking", tracking_code=code)
        elif kind == "estimate":
            code = re.sub(r"[^A-Z0-9-]", "", raw_code)[:24]
            if 6 <= len(code) <= 24:
                return redirect("online_repair_tracking", tracking_code=code)
        elif kind == "repair":
            code = re.sub(r"[^0-9]", "", raw_code)[:20]
            if 6 <= len(code) <= 20:
                return redirect("short_repair_status", code=code)
        else:
            error = "نوع پیگیری را انتخاب کنید."
        if not error:
            error = "کد رهگیری واردشده معتبر نیست؛ آن را از پیامک یا رسید کپی کنید."
    return render(request, "public_tracking_hub.html", {"kind": kind, "code": raw_code, "error": error})


@login_required(login_url="/login/")
def legacy_client_reception(request, legacy_id):
    """Handle obsolete CakePHP client reception links without a 404 ticket.

    Legacy numeric IDs are not globally unique in the multi-tenant database and
    therefore must never be treated as current Repair primary keys. Workshop
    users are taken to their searchable reception list; customer accounts are
    taken to the repaired account history section.
    """
    profile = getattr(request.user, "saas_profile", None)
    if getattr(request.user, "is_superuser", False):
        return redirect(f"/saas-admin/tickets/?q={legacy_id}")
    if profile and profile.public_role in {"individual", "technician"}:
        return redirect("/account/#my-repairs")
    return redirect(f"/repairs/?q={legacy_id}&status=all")

def panel_url_for_request(request):
    host = request.get_host()
    host_ascii = normalize_digits(host)
    scheme = "https" if request.is_secure() else "http"
    if host_ascii.startswith("127.0.0.1") or host_ascii.startswith("localhost"):
        return f"{scheme}://{host_ascii}/panel/"
    parts = host_ascii.split(":", 1)
    domain = parts[0]
    port = f":{parts[1]}" if len(parts) == 2 else ""
    if domain.startswith("panel."):
        return f"{scheme}://{domain}{port}/panel/"
    return f"{scheme}://panel.{domain}{port}/panel/"

def public_workshop_search_path(**params):
    cleaned = {key: value for key, value in params.items() if value}
    if not cleaned:
        return reverse("public_workshop_search")
    return f"{reverse('public_workshop_search')}?{urlencode(cleaned)}"

def public_local_seo_links():
    cache_key = "iranfixit:public-local-seo-links:v2"
    try:
        cached = cache.get(cache_key)
    except Exception:
        cached = None
    if isinstance(cached, dict) and cached.get("all_links") is not None:
        return cached

    active_workshops = Organization.objects.filter(
        organization_type=Organization.TYPE_WORKSHOP,
        status__in=["trial", "active"],
    )
    city_rows = (
        active_workshops.exclude(city="")
        .values("city")
        .annotate(total=Count("id"))
        .filter(total__gte=3)
        .order_by("-total", "city")[:8]
    )
    cities = [row["city"] for row in city_rows if row.get("city")]

    brands = list(
        PlatformCatalogItem.objects.filter(item_type="device_brand", is_active=True)
        .order_by("sort_order", "name")
        .values_list("name", flat=True)[:8]
    )
    models = list(
        PlatformCatalogItem.objects.filter(item_type="device_model", is_active=True)
        .order_by("parent_name", "sort_order", "name")
        .values("name", "parent_name")[:8]
    )

    city_links = [
        {"label": f"تعمیر موبایل و پیدا کردن تعمیرگاه در {city}", "href": public_workshop_search_path(city=city)}
        for city in cities[:8]
    ]
    brand_links = [
        {
            "label": f"تعمیر موبایل {brand} در سراسر ایران",
            "href": public_workshop_search_path(brand=brand),
        }
        for brand in brands[:8]
    ]
    model_links = [
        {
            "label": f"تعمیر {model['parent_name']} {model['name']}".strip(),
            "href": public_workshop_search_path(brand=model.get("parent_name", ""), model=model.get("name", "")),
        }
        for model in models[:6]
        if model.get("name")
    ]
    result = {
        "city_links": city_links,
        "brand_links": brand_links,
        "model_links": model_links,
        "all_links": city_links + brand_links + model_links,
    }
    try:
        cache.set(cache_key, result, 600)
    except Exception:
        pass
    return result

def _public_workshop_profile_map(organizations):
    """Read only the bounded set of public workshop profiles in their tenant schemas."""
    organizations = list(organizations)
    profile_map = {}
    if not organizations:
        return profile_map

    if connection.vendor == "postgresql" and getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        from django_tenants.utils import schema_context

        for organization in organizations:
            schema_name = (organization.schema_name or "").strip()
            if not schema_name or not re.fullmatch(r"[A-Za-z0-9_]+", schema_name):
                continue
            try:
                with schema_context(schema_name):
                    profile = WorkshopProfile.all_objects.filter(organization_id=organization.pk).order_by("id").first()
                    if profile is None:
                        legacy_profile = WorkshopProfile.all_objects.filter(pk=1).first()
                        if legacy_profile and legacy_profile.organization_id in (None, organization.pk):
                            profile = legacy_profile
                    profile_map[organization.pk] = profile
            except Exception:
                logger.exception("Could not read public workshop profile", extra={"organization_id": organization.pk})
                profile_map[organization.pk] = None
        return profile_map

    organization_ids = [organization.pk for organization in organizations]
    profile_map = {
        profile.organization_id: profile
        for profile in WorkshopProfile.all_objects.filter(organization_id__in=organization_ids)
    }
    if len(organizations) == 1 and organizations[0].pk not in profile_map:
        legacy_profile = WorkshopProfile.all_objects.filter(pk=1).first()
        if legacy_profile and legacy_profile.organization_id in (None, organizations[0].pk):
            profile_map[organizations[0].pk] = legacy_profile
    return profile_map


def _public_map_url(latitude, longitude):
    try:
        latitude = float(latitude)
        longitude = float(longitude)
    except (TypeError, ValueError):
        return ""
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return ""
    return f"https://www.google.com/maps/search/?api=1&query={latitude:.7f}%2C{longitude:.7f}"


def _public_workshop_metrics(organization):
    """Return aggregate-only counts; never expose repair/customer records publicly."""
    from django.db.models import Count, Q

    empty = {"acceptance_count": 0, "successful_count": 0, "resolved_count": 0, "success_rate": None}
    schema_name = (organization.schema_name or "").strip()
    if connection.vendor == "postgresql" and getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        if not schema_name or not re.fullmatch(r"[A-Za-z0-9_]+", schema_name):
            return empty
        from django_tenants.utils import schema_context

        try:
            with schema_context(schema_name):
                # Public requests have no active-tenant context. TenantManager.objects
                # therefore deliberately returns .none(); this explicit schema and
                # organization filter is the safe scope for aggregate public metrics.
                counts = Repair.all_objects.filter(organization_id=organization.pk).aggregate(
                    acceptance_count=Count("id"),
                    successful_count=Count("id", filter=Q(repair_result="success")),
                    resolved_count=Count("id", filter=Q(repair_result__in=["success", "failed", "no_action"])),
                )
        except Exception:
            logger.exception("Could not read public workshop aggregate metrics", extra={"organization_id": organization.pk})
            return empty
    else:
        try:
            counts = Repair.all_objects.filter(organization_id=organization.pk).aggregate(
                acceptance_count=Count("id"),
                successful_count=Count("id", filter=Q(repair_result="success")),
                resolved_count=Count("id", filter=Q(repair_result__in=["success", "failed", "no_action"])),
            )
        except Exception:
            return empty
    total_resolved = int(counts.get("resolved_count") or 0)
    successful = int(counts.get("successful_count") or 0)
    return {
        "acceptance_count": int(counts.get("acceptance_count") or 0),
        "successful_count": successful,
        "resolved_count": total_resolved,
        "success_rate": round(successful * 100 / total_resolved) if total_resolved else None,
    }


def public_home(request):
    code = only_digits(request.GET.get("code"))
    workshop = WorkshopProfile.current()
    workshop_phone = workshop.support_phone or workshop.mobile or workshop.phone or ""
    branding = PlatformBrandingSetting.current()
    request._iranfixit_platform_branding = branding
    if code:
        return redirect("repairs:customer_review", code=code)

    try:
        hero_slides = list(
            PlatformHomeHero.objects.filter(is_active=True)
            .order_by("sort_order", "id")[:6]
        )
    except (OperationalError, ProgrammingError):
        hero_slides = []
    public_auction_count = AuctionItem.objects.exclude(status="draft").count()
    operational_snapshot = PlatformDashboardSnapshot.objects.filter(key="operational").only(
        "payload", "generated_at"
    ).first()
    operational_payload = operational_snapshot.payload if operational_snapshot and isinstance(operational_snapshot.payload, dict) else {}
    public_success_rate = max(0, min(100, int(operational_payload.get("success_rate_current_month") or 0)))
    public_stats = [
        {"label": "کل پذیرش‌های ثبت‌شده", "value": int(operational_payload.get("receptions_total") or 0), "icon": "clipboard-check"},
        {"label": "پذیرش ماه جاری", "value": int(operational_payload.get("receptions_current_month") or 0), "icon": "calendar-days"},
        {"label": "نرخ تعمیر موفق ماه", "value": public_success_rate, "suffix": "٪", "icon": "badge-check"},
        {"label": "تعمیرگاه فعال", "value": Organization.objects.filter(organization_type=Organization.TYPE_WORKSHOP, status__in=["trial", "active"]).count(), "icon": "store"},
    ]
    featured_organizations = list(
        Organization.objects.filter(
            organization_type=Organization.TYPE_WORKSHOP,
            status__in=["trial", "active"],
        )
        .annotate(
            active_technician_count=Count(
                "memberships",
                filter=Q(memberships__role="technician", memberships__status="active"),
                distinct=True,
            ),
        )
        .order_by("-updated_at", "name")[:6]
    )
    featured_profiles = _public_workshop_profile_map(featured_organizations)
    featured_workshops = []
    for organization in featured_organizations:
        specialties = (organization.metadata or {}).get("specialties") or (organization.metadata or {}).get("services") or []
        if isinstance(specialties, str):
            specialties = [item.strip() for item in re.split(r"[,،\n]", specialties) if item.strip()]
        elif not isinstance(specialties, (list, tuple)):
            specialties = []
        featured_workshops.append({
            "organization": organization,
            "profile": featured_profiles.get(organization.pk),
            "specialties": [str(item).strip() for item in specialties if str(item).strip()][:3],
        })
    featured_auctions = []
    for auction in AuctionItem.objects.filter(status="open").order_by("-created_at")[:3]:
        auction.display_minimum = money_display(auction.minimum_public_bid)
        featured_auctions.append(auction)

    # Default plans are seeded during bootstrap/migrations. Avoid the former
    # get_or_create-heavy catalogue sync on every public homepage request.
    public_plan_qs = (
        SubscriptionPlan.objects.filter(is_active=True, is_public=True)
        .prefetch_related("module_accesses__module")
        .order_by("sort_order", "price_toman")
    )
    active_plans = list(public_plan_qs)
    if not active_plans:
        ensure_default_plans()
        active_plans = list(
            SubscriptionPlan.objects.filter(is_active=True, is_public=True)
            .prefetch_related("module_accesses__module")
            .order_by("sort_order", "price_toman")
        )
    period_labels = dict(SubscriptionPlan.PERIOD_CHOICES)
    def _public_plan_priority(plan):
        code = (plan.code or "").lower()
        name = (plan.name or "").lower()
        if int(plan.trial_days or 0) == 30 or "trial" in code or "آزمایشی" in name or "تست" in name:
            return (0, int(plan.sort_order or 0), int(plan.price_toman or 0))
        if not plan.price_toman or "free" in code or "رایگان" in name:
            return (1, int(plan.sort_order or 0), 0)
        if int(plan.duration_months or 0) >= 12 or "annual" in code or "سالانه" in name:
            return (2, int(plan.sort_order or 0), int(plan.price_toman or 0))
        return (3, int(plan.sort_order or 0), int(plan.price_toman or 0))
    active_plans = sorted(active_plans, key=_public_plan_priority)[:4]
    plan_cards = []
    for index, plan in enumerate(active_plans):
        storage_mb = int(plan.storage_mb or 0)
        storage_label = f"{storage_mb // 1024} گیگابایت" if storage_mb >= 1024 else f"{storage_mb} مگابایت"
        plan_cards.append({
            "name": plan.name,
            "tagline": plan.tagline,
            "badge_text": plan.badge_text,
            "period_label": f"{plan.duration_months} ماهه",
            "price": "رایگان" if not plan.effective_price_toman else money_display(plan.effective_price_toman),
            "base_price": money_display(plan.price_toman),
            "discount_percent": plan.discount_percent,
            "is_free": not bool(plan.price_toman),
            "trial_days": plan.trial_days,
            "max_internal_users": plan.max_internal_users,
            "max_technicians": plan.max_technicians,
            "max_repairs": ("نامحدود" if not plan.max_repairs_per_month else money_display(plan.max_repairs_per_month)),
            "storage_label": storage_label,
            "allow_parts_market": plan.allow_parts_market,
            "allow_accounting": plan.allow_accounting,
            "modules": [access.module.name for access in plan.module_accesses.all() if access.included and access.module.is_active][:11],
            "featured": bool(plan.is_featured or plan.code == "annual-panel" or "سالانه" in (plan.name or "")),
        })

    account_url = role_home_url(request.user) if request.user.is_authenticated else "/login/"
    support_phone_plain = only_digits(branding.contact_phone or workshop.support_phone or workshop.mobile or workshop.phone)
    local_seo = public_local_seo_links()
    local_search_schema = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": "جستجوی محلی تعمیرگاه موبایل در ایران فیکسیت",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": index + 1,
                "name": link["label"],
                "url": request.build_absolute_uri(link["href"]),
            }
            for index, link in enumerate(local_seo["city_links"][:12])
        ],
    }
    return render(request, "public_home.html", {
        "panel_url": panel_url_for_request(request),
        "account_url": account_url,
        "workshop": workshop,
        "branding": branding,
        "hero_slides": hero_slides,
        "theft_setting": _theft_setting_snapshot(),
        "support_phone_plain": support_phone_plain,
        "public_auction_count": public_auction_count,
        "public_stats": public_stats,
        "featured_workshops": featured_workshops,
        "public_success_rate": public_success_rate,
        "public_stats_generated_at": operational_snapshot.generated_at if operational_snapshot else None,
        "featured_auctions": featured_auctions,
        "plan_cards": plan_cards,
        "login_form_data": {},
        "canonical_url": request.build_absolute_uri(reverse("public_home")),
        "site_root": request.build_absolute_uri("/").rstrip("/"),
        "local_seo": local_seo,
        "trust_badges": PlatformTrustBadge.objects.filter(is_active=True),
        "local_search_schema_json": json.dumps(local_search_schema, ensure_ascii=False),
    })

def theft_imei_identity(imei):
    imei = only_digits(imei)
    tac = imei[:8] if len(imei) >= 8 else ""
    if len(imei) != 15 or not tac:
        return None
    external_match = lookup_tac_external(imei)
    catalog_match = None if external_match else (load_local_tac_catalog().get(tac) or TAC_CATALOG.get(tac))
    history_match = infer_device_from_history(tac) if not external_match and not catalog_match else None
    bundled_match = lookup_bundled_tac(tac) if not external_match and not catalog_match and not history_match else None
    if external_match:
        identity = dict(external_match)
        identity["source"] = identity.get("source") or "external"
    elif catalog_match:
        identity = {
            "brand": catalog_match.get("brand", ""),
            "model": decorate_model_with_alias(catalog_match.get("brand", ""), catalog_match.get("model", "")),
            "technical_model": catalog_match.get("model", ""),
            "marketing_name": marketing_alias_for_model(catalog_match.get("brand", ""), catalog_match.get("model", "")),
            "source": "catalog",
        }
    elif history_match and history_match.get("source") in {"external", "catalog", "manual"}:
        identity = {
            "brand": history_match.get("brand", ""),
            "model": decorate_model_with_alias(history_match.get("brand", ""), history_match.get("model", "")),
            "technical_model": history_match.get("model", ""),
            "marketing_name": history_match.get("marketing_alias", ""),
            "source": history_match.get("source", "catalog"),
        }
    elif bundled_match:
        identity = {
            "brand": bundled_match.get("brand", ""),
            "model": bundled_match.get("model", ""),
            "technical_model": bundled_match.get("model", ""),
            "marketing_name": marketing_alias_for_model(bundled_match.get("brand", ""), bundled_match.get("model", "")),
            "source": "bundled_tac",
        }
    else:
        return None
    if identity.get("brand") or identity.get("model"):
        return identity
    return None

def public_theft_imei_lookup(request):
    imei = only_digits(request.GET.get("imei"))
    if len(imei) != 15:
        return JsonResponse({"ok": False, "error": "IMEI باید دقیقاً ۱۵ رقم باشد."}, status=400)
    # Limit public IMEI enumeration; key material is a one-way digest, not raw IP.
    import hashlib

    ip_key = hashlib.sha256((client_ip_address(request) or "unknown").encode("utf-8")).hexdigest()
    throttle_key = f"public-theft-imei-lookup:{ip_key}"
    try:
        if cache.add(throttle_key, 1, timeout=900):
            lookup_count = 1
        else:
            lookup_count = cache.incr(throttle_key)
    except Exception:
        lookup_count = 1
    if lookup_count > 60:
        response = JsonResponse({"ok": False, "error": "تعداد استعلام‌ها زیاد است؛ کمی بعد دوباره تلاش کنید."}, status=429)
        response["Retry-After"] = "900"
        return response
    identity = theft_imei_identity(imei)
    active_report = (
        ImeiReport.objects.filter(imei=imei, report_type=ImeiReport.THEFT, is_active=True)
        .filter(Q(valid_until__isnull=True) | Q(valid_until__gt=timezone.now()))
        .order_by("-created_at")
        .first()
    )
    stolen = bool(active_report)
    status_message = (
        "این IMEI در فهرست گزارش‌های فعال سرقت/مفقودی قرار دارد."
        if stolen
        else "برای این IMEI گزارش فعال سرقت یا مفقودی پیدا نشد."
    )
    payload = {
        "ok": True,
        "imei": imei,
        "stolen": stolen,
        "status_message": status_message,
        "device_identified": bool(identity),
        "manual_allowed": not bool(identity),
        "brand": (identity or {}).get("brand") or "",
        "model": (identity or {}).get("model") or (identity or {}).get("technical_model") or "",
        "technical_model": (identity or {}).get("technical_model") or "",
        "marketing_name": (identity or {}).get("marketing_name") or "",
        "source": (identity or {}).get("source") or "unknown",
    }
    # Public due-diligence result is limited to technical repair facts only.
    # Never return owner, phone, workshop, receipt, address, notes, or prices.
    try:
        payload["repair_history"] = _anonymized_imei_history_payload(imei)
    except Exception:
        logger.exception("Public anonymized IMEI repair history lookup failed")
        payload["repair_history"] = []
    if active_report:
        payload["theft_report"] = {
            "title": active_report.title or "گزارش سرقت فعال",
            "date": format_jalali_date(active_report.created_at),
            "device": active_report.device_label,
        }
    return JsonResponse(payload)

@require_GET
def public_catalog_model_suggest(request):
    """Return a small, searchable slice of active catalog models for public forms."""
    query = normalize_digits(request.GET.get("q", "")).strip()
    brand = normalize_digits(request.GET.get("brand", "")).strip()
    if len(query) < 2:
        return JsonResponse({"results": [], "minimum_length": 2})

    models_qs = PlatformCatalogItem.objects.filter(
        item_type="device_model",
        is_active=True,
    ).filter(
        Q(name__icontains=query)
        | Q(code__icontains=query)
        | Q(normalized_name__icontains=query)
    )
    if brand:
        models_qs = models_qs.filter(parent_name__iexact=brand)

    results = [
        {
            "id": item["id"],
            "name": item["name"],
            "brand": item["parent_name"],
            "label": " ".join(part for part in (item["parent_name"], item["name"]) if part),
        }
        for item in models_qs.order_by()
        .values("name", "parent_name")
        .annotate(id=Min("id"))
        .order_by("parent_name", "name")[:20]
    ]
    return JsonResponse({"results": results, "has_more": len(results) == 20})


def _theft_payment_callback_payload(request):
    payload = {}
    for source in (request.GET, request.POST):
        if len(source) > 50:
            raise SuspiciousOperation("Payment callback contains too many fields")
        for key in source.keys():
            values = [str(value)[:1000] for value in source.getlist(key)[:10]]
            payload[str(key)[:100]] = values if len(values) > 1 else (values[0] if values else "")
    return payload

def _theft_setting_snapshot():
    with public_schema_context():
        setting = TheftReportSetting.current()
        return {
            "is_enabled": setting.is_enabled,
            "payment_required": setting.payment_required,
            "price_toman": Decimal(setting.price_toman or 0),
            "service_title": setting.service_title,
            "approval_mode": setting.approval_mode,
            "public_cta_enabled": setting.public_cta_enabled,
            "base_validity_days": setting.base_validity_days,
            "renewal_months": setting.renewal_months,
            "renewal_price_toman": Decimal(setting.renewal_price_toman or 0),
            "renewal_reminder_days_before": setting.renewal_reminder_days_before,
            "renewal_sms_enabled": setting.renewal_sms_enabled,
            "terms_version": setting.terms_version,
            "terms_text": setting.terms_text,
        }

def _theft_resume_payment(request, payment):
    setting = payment.gateway_setting
    if setting.gateway in {"sep", "sadad"}:
        return render(request, "billing/payment_redirect.html", {
            "payment": payment, "form_action": setting.payment_url, "form_fields": {"Token": payment.token},
        })
    if setting.gateway == "mellat":
        return render(request, "billing/payment_redirect.html", {
            "payment": payment, "form_action": setting.payment_url, "form_fields": {"RefId": payment.token},
        })
    if setting.gateway == "zarinpal":
        return redirect(zarinpal_interstitial_url(payment.token, sandbox=bool(setting.sandbox)))
    if setting.gateway == "zibal":
        return redirect(f"{setting.payment_url.rstrip('/')}/{payment.token}")
    raise GatewayError("امکان ادامه تراکنش قبلی وجود ندارد.")

def _public_site_absolute(request, path):
    base = (getattr(settings, "PUBLIC_SITE_URL", "") or "").strip().rstrip("/")
    if base:
        return f"{base}/{str(path).lstrip('/')}"
    return request.build_absolute_uri(path)

def _send_theft_tracking_message(request, report):
    tracking_url = _public_site_absolute(request, reverse("public_theft_tracking", kwargs={"tracking_code": report.tracking_code}))
    rendered = render_configured_sms(
        "theft_report_tracking",
        {"reporter_name": report.reporter_name, "imei": report.imei, "theft_tracking_code": report.tracking_code, "theft_tracking_link": tracking_url},
        fallback_body=f"{report.reporter_name} عزیز؛ گزارش سرقت IMEI {report.imei} ثبت شد. کد پیگیری: {report.tracking_code} {tracking_url}",
    )
    provider = SmsProviderSetting.current()
    return send_sms(
        provider,
        report.reporter_phone,
        rendered.body,
        refresh_balance=False,
        pattern_code=rendered.pattern_code,
        pattern_params=rendered.pattern_params,
    )

def _send_theft_renewed_message(request, report):
    tracking_url = _public_site_absolute(request, reverse("public_theft_tracking", kwargs={"tracking_code": report.tracking_code}))
    body = f"{report.reporter_name} عزیز؛ اعتبار هشدار IMEI شما تا {timezone.localtime(report.valid_until):%Y-%m-%d} تمدید شد. {tracking_url}"
    return send_sms(SmsProviderSetting.current(), report.reporter_phone, body)

def _safe_theft_completion_notifications(request, report, payment=None):
    """Deliver completion side effects idempotently without breaking payment.

    The PSP-confirmed payment and persisted theft report are the source of
    truth. A short database claim prevents concurrent callbacks/workers from
    sending the tracking SMS more than once. A crashed claim becomes retryable
    after ten minutes.
    """
    sms_sent = False
    notification_errors = []
    claimed = payment is None
    payment_pk = getattr(payment, "pk", None)

    if payment_pk:
        now = timezone.now()
        claim_timeout = now - timedelta(minutes=10)
        with transaction.atomic():
            locked = TheftReportPayment.all_objects.select_for_update().get(pk=payment_pk)
            if locked.notification_sent_at:
                return True
            if locked.notification_claimed_at and locked.notification_claimed_at >= claim_timeout:
                return False
            locked.notification_claimed_at = now
            locked.notification_error = ""
            locked.save(update_fields=["notification_claimed_at", "notification_error", "updated_at"])
            claimed = True

    if not claimed:
        return False

    try:
        result = _send_theft_tracking_message(request, report)
        sms_sent = bool(getattr(result, "success", False))
        if not sms_sent:
            notification_errors.append(str(getattr(result, "error", "ارسال پیامک ناموفق بود") or "ارسال پیامک ناموفق بود")[:220])
    except Exception as exc:  # external provider/runtime failure; payment stays successful
        logger.exception("Theft tracking SMS failed for report=%s payment=%s", report.pk, payment_pk)
        notification_errors.append(f"خطای پیامک: {exc}"[:220])

    try:
        _notify_theft_superadmins(request, report=report)
    except Exception as exc:  # shared-schema/push failure must not fail callback
        logger.exception("Theft superadmin notification failed for report=%s payment=%s", report.pk, payment_pk)
        notification_errors.append(f"خطای اعلان مدیریت: {exc}"[:220])

    if payment_pk:
        TheftReportPayment.all_objects.filter(pk=payment_pk).update(
            notification_error=" | ".join(notification_errors)[:500],
            notification_claimed_at=None,
            notification_sent_at=(timezone.now() if sms_sent else None),
            updated_at=timezone.now(),
        )
    return sms_sent

def _notify_theft_superadmins(request, *, report=None, sighting=None):
    organization = getattr(request, "organization", None)
    imei = getattr(report, "imei", "") or getattr(sighting, "imei", "")
    detail = "گزارش سرقت جدید ثبت شد" if report is not None else "گوشی دارای هشدار سرقت در پذیرش مشاهده شد"
    source_schema = getattr(connection, "schema_name", "") or ""
    metadata = {
        "imei": imei,
        "report_id": getattr(report, "id", None),
        "sighting_id": getattr(sighting, "id", None),
        "organization_id": getattr(organization, "id", None),
        "organization_name": getattr(organization, "name", ""),
        "schema_name": source_schema,
    }
    with public_schema_context():
        audit_filter = {
            "action": "theft_sighting_reported",
            "metadata__schema_name": source_schema,
        }
        if report is not None and getattr(report, "id", None):
            audit_filter["metadata__report_id"] = report.id
        elif sighting is not None and getattr(sighting, "id", None):
            audit_filter["metadata__sighting_id"] = sighting.id
        already_notified = PlatformAuditLog.objects.filter(**audit_filter).exists()
        if not already_notified:
            PlatformAuditLog.objects.create(
                actor=request.user if getattr(request, "user", None) and request.user.is_authenticated else None,
                action="theft_sighting_reported",
                organization=organization,
                description=f"{detail}: IMEI {imei}",
                ip_address=client_ip_address(request),
                metadata=metadata,
            )
        admin_ids = [] if already_notified else list(User.objects.filter(is_superuser=True, is_active=True).values_list("id", flat=True))
    if not admin_ids:
        return
    transaction.on_commit(lambda: send_to_users(
        admin_ids,
        title="هشدار سرقت ایران فیکسیت",
        message=f"{detail} | IMEI {imei}",
        link="/saas-admin/stolen-phones/?sighting=open",
        tag=f"theft-{imei}",
        level="warning",
    ), robust=True)

def _create_theft_report_from_payload(request, payload, *, payment=None):
    imei = only_digits(payload.get("imei"))
    if len(imei) != 15:
        raise ValidationError("IMEI ذخیره‌شده معتبر نیست.")
    # A row lock cannot protect the "no report exists yet" case. PostgreSQL's
    # transaction advisory lock serializes free and paid submissions for the
    # same IMEI and prevents two active reports from concurrent callbacks.
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"imei-theft:{imei}"])
    ImeiReport.objects.filter(
        imei=imei, report_type=ImeiReport.THEFT, is_active=True, valid_until__lte=timezone.now()
    ).update(is_active=False)
    existing = ImeiReport.objects.select_for_update().filter(
        imei=imei,
        report_type=ImeiReport.THEFT,
    ).filter(
        Q(approval_status="pending")
        | Q(approval_status="approved", is_active=True, valid_until__gt=timezone.now())
    ).first()
    if existing:
        same_phone = normalize_phone(existing.reporter_phone) == normalize_phone(payload.get("reporter_phone", ""))
        same_national_code = only_digits(getattr(existing, "national_code", "")) == only_digits(payload.get("national_code", ""))
        if same_phone and same_national_code:
            return existing, False
        raise ValidationError("برای این IMEI یک گزارش فعال یا در انتظار بررسی با مالک دیگری وجود دارد.")
    latitude = Decimal(str(payload["latitude"])) if payload.get("latitude") not in {None, ""} else None
    longitude = Decimal(str(payload["longitude"])) if payload.get("longitude") not in {None, ""} else None
    description_parts = [
        payload.get("description", ""),
        f"کد ملی مالک: {payload.get('national_code', '')}",
        f"موبایل تأییدشده: {payload.get('reporter_phone', '')}",
        f"کد/شماره پیگیری انتظامی: {payload.get('police_tracking_code') or '-'}",
        f"زمان تقریبی رخداد: {payload.get('lost_at') or '-'}",
        f"محل تقریبی: {payload.get('location_address') or '-'}",
    ]
    theft_setting = _theft_setting_snapshot()
    approval_mode = theft_setting.get("approval_mode", "manual")
    automatic_approval = approval_mode == "automatic"
    report = ImeiReport.objects.create(
        imei=imei,
        report_type=ImeiReport.THEFT,
        title=payload.get("title", "گزارش سرقت"),
        description="\n".join(x for x in description_parts if x).strip(),
        reporter_name=payload.get("reporter_name", ""),
        reporter_phone=payload.get("reporter_phone", ""),
        reward_amount_toman=positive_money(payload.get("reward_amount_toman")),
        workshop_contact_visible=bool(payload.get("workshop_contact_visible")),
        national_code=payload.get("national_code", ""),
        device_brand=payload.get("device_brand", ""),
        device_model=payload.get("device_model", ""),
        lookup_source=payload.get("device_source") or "catalog_manual",
        is_device_verified=bool(payload.get("is_device_verified")),
        approval_status=("approved" if automatic_approval else "pending"),
        approved_at=(timezone.now() if automatic_approval else None),
        location_address=payload.get("location_address", ""),
        latitude=latitude,
        longitude=longitude,
        otp_verified_at=timezone.now(),
        police_tracking_code=payload.get("police_tracking_code", ""),
        incident_at=payload.get("lost_at", ""),
        incident_kind=payload.get("incident_kind", "stolen") if payload.get("incident_kind") in {"stolen", "lost"} else "stolen",
        police_reported=bool(payload.get("police_reported")),
        valid_until=timezone.now() + timedelta(days=max(int(theft_setting.get("base_validity_days") or 30), 1)),
        terms_version=theft_setting.get("terms_version", "1.0"),
        terms_accepted_at=timezone.now(),
        consent_ip=client_ip_address(request),
        is_active=automatic_approval,
    )
    if payment is not None:
        payment.report = report
    return report, True

def public_theft_report(request):
    workshop = WorkshopProfile.current()
    theft_setting = _theft_setting_snapshot()
    errors = {}
    initial_imei = normalize_digits(request.GET.get("imei", "")).strip() if request.method == "GET" else ""
    form_data = {
        "imei": normalize_digits(request.POST.get("imei", "")).strip() if request.method == "POST" else initial_imei,
        "device_brand": normalize_digits(request.POST.get("device_brand", "")).strip() if request.method == "POST" else "",
        "device_model": normalize_digits(request.POST.get("device_model", "")).strip() if request.method == "POST" else "",
        "device_source": normalize_digits(request.POST.get("device_source", "")).strip() if request.method == "POST" else "",
        "title": normalize_digits(request.POST.get("title", "")).strip() if request.method == "POST" else "",
        "description": normalize_digits(request.POST.get("description", "")).strip() if request.method == "POST" else "",
        "reporter_name": normalize_digits(request.POST.get("reporter_name", "")).strip() if request.method == "POST" else "",
        "reporter_phone": normalize_phone(request.POST.get("reporter_phone", "")) if request.method == "POST" else "",
        "reward_amount_toman": normalize_digits(request.POST.get("reward_amount_toman", "0")).strip() if request.method == "POST" else "0",
        "workshop_contact_visible": request.POST.get("workshop_contact_visible") == "on" if request.method == "POST" else False,
        "national_code": only_digits(request.POST.get("national_code", "")) if request.method == "POST" else "",
        "police_tracking_code": normalize_digits(request.POST.get("police_tracking_code", "")).strip() if request.method == "POST" else "",
        "police_reported": request.POST.get("police_reported", "") == "yes" if request.method == "POST" else False,
        "incident_kind": request.POST.get("incident_kind", "stolen") if request.method == "POST" else "stolen",
        "lost_at": normalize_digits(request.POST.get("lost_at", "")).strip() if request.method == "POST" else "",
        "location_address": normalize_digits(request.POST.get("location_address", "")).strip() if request.method == "POST" else "",
        "latitude": (request.POST.get("latitude", "") or "").strip() if request.method == "POST" else "",
        "longitude": (request.POST.get("longitude", "") or "").strip() if request.method == "POST" else "",
        "otp_token": (request.POST.get("otp_token", "") or "").strip() if request.method == "POST" else "",
    }
    device_identity = None
    catalog_brands = list(
        PlatformCatalogItem.objects.filter(item_type="device_brand", is_active=True)
        .order_by("sort_order", "name")
        .values_list("name", flat=True)
        .distinct()
    )
    catalog_model_map = {}
    catalog_model_seen = {}
    for brand_name, model_name in PlatformCatalogItem.objects.filter(
        item_type="device_model", is_active=True, parent_name__in=catalog_brands
    ).order_by("sort_order", "name").values_list("parent_name", "name"):
        brand_seen = catalog_model_seen.setdefault(brand_name, set())
        if model_name not in brand_seen:
            catalog_model_map.setdefault(brand_name, []).append(model_name)
            brand_seen.add(model_name)
    if request.method == "GET" and len(only_digits(form_data["imei"])) == 15:
        device_identity = theft_imei_identity(form_data["imei"])
    if not theft_setting["is_enabled"]:
        errors["general"] = "ثبت عمومی گزارش سرقت موقتاً توسط مرکز کنترل غیرفعال است."
    if request.method == "POST" and theft_setting["is_enabled"]:
        imei = only_digits(form_data["imei"])
        if len(imei) != 15:
            errors["imei"] = "IMEI برای ثبت قانونی گزارش سرقت الزامی و باید دقیقاً ۱۵ رقم باشد."
        else:
            ImeiReport.objects.filter(
                imei=imei, report_type=ImeiReport.THEFT, is_active=True, valid_until__lte=timezone.now()
            ).update(is_active=False)
        if len(imei) == 15 and ImeiReport.objects.filter(
            imei=imei,
            report_type=ImeiReport.THEFT,
        ).filter(
            Q(approval_status="pending")
            | Q(approval_status="approved", is_active=True, valid_until__gt=timezone.now())
        ).exists():
            errors["imei"] = "برای این IMEI قبلاً گزارش فعال یا در انتظار بررسی ثبت شده است."
        elif len(imei) == 15:
            device_identity = theft_imei_identity(imei)
            if device_identity:
                form_data["device_brand"] = device_identity.get("brand") or form_data["device_brand"]
                form_data["device_model"] = device_identity.get("model") or device_identity.get("technical_model") or form_data["device_model"]
                form_data["device_source"] = device_identity.get("source") or "external"
            elif not form_data["device_brand"] or not form_data["device_model"]:
                errors["device_model"] = "برند و مدل دستگاه را انتخاب کنید."
            elif form_data["device_brand"] not in catalog_brands:
                errors["device_model"] = "برند انتخاب‌شده در مخزن مرکز کنترل وجود ندارد."
            elif not PlatformCatalogItem.objects.filter(
                item_type="device_model",
                is_active=True,
                parent_name__iexact=form_data["device_brand"],
                name__iexact=form_data["device_model"],
            ).exists():
                errors["device_model"] = "مدل انتخاب‌شده متعلق به برند انتخابی نیست."
        if len(form_data["title"]) < 4:
            errors["title"] = "عنوان گزارش را کامل وارد کنید."
        if len(form_data["reporter_name"]) < 3:
            errors["reporter_name"] = "نام و نام خانوادگی مالک را کامل وارد کنید."
        if not is_valid_iranian_national_code(form_data["national_code"]):
            errors["national_code"] = "کد ملی معتبر نیست."
        if not re.fullmatch(r"09\d{9}", form_data["reporter_phone"] or ""):
            errors["reporter_phone"] = "شماره موبایل مالک باید معتبر و قابل تأیید باشد."
        if request.POST.get("terms_accepted") != "on":
            errors["terms_accepted"] = "برای ادامه، قوانین خدمت را مطالعه و تأیید کنید."
        latitude = longitude = None
        try:
            latitude = Decimal(form_data["latitude"])
            longitude = Decimal(form_data["longitude"])
            if not (Decimal("24") <= latitude <= Decimal("40") and Decimal("43") <= longitude <= Decimal("64")):
                raise InvalidOperation
        except (InvalidOperation, TypeError):
            errors["map_location"] = "محل تقریبی گم‌شدن یا سرقت را روی نقشه انتخاب کنید."
        if not form_data["location_address"] and latitude is not None and longitude is not None:
            errors["map_location"] = "آدرس محل را از روی نقشه دریافت یا دستی کامل کنید."
        challenge = verified_challenge(form_data["otp_token"], form_data["reporter_phone"], "theft_report") if form_data["reporter_phone"] and form_data["otp_token"] else None
        if not challenge:
            errors["otp_code"] = "شماره موبایل مالک باید با کد یکبار مصرف تأیید شود."
        reward_amount = positive_money(form_data.get("reward_amount_toman"))
        if reward_amount and reward_amount < Decimal("100000"):
            errors["reward_amount_toman"] = "برای جایزه، مبلغ صفر یا حداقل ۱۰۰ هزار تومان وارد کنید."
        if reward_amount > Decimal("100000000"):
            errors["reward_amount_toman"] = "مبلغ جایزه برای ثبت آنلاین نمی‌تواند بیشتر از ۱۰۰ میلیون تومان باشد."
        requires_payment = bool(theft_setting["payment_required"] or reward_amount > 0)
        if theft_setting["payment_required"] and theft_setting["price_toman"] <= 0:
            errors["general"] = "تعرفه ثبت گزارش سرقت هنوز توسط مرکز کنترل تعیین نشده است."
        if not errors:
            payload = {key: value for key, value in form_data.items() if key != "otp_token"}
            payload.update({
                "imei": imei,
                "latitude": str(latitude),
                "longitude": str(longitude),
                "is_device_verified": bool(device_identity),
                "device_source": (device_identity or {}).get("source") or form_data.get("device_source") or "catalog_manual",
                "reward_amount_toman": str(reward_amount),
            })
            if requires_payment:
                gateway = PaymentGatewaySetting.platform_active_one()
                if not gateway or not gateway.is_configured:
                    errors["general"] = "درگاه پرداخت ثبت گزارش سرقت آماده نیست."
                else:
                    abandoned_before = timezone.now() - timedelta(minutes=20)
                    try:
                        with transaction.atomic():
                            # A row that never received a PSP token is safe to expire after
                            # a short setup window. A token-bearing transaction may already
                            # have charged the customer, so keep it locked for 24 hours and
                            # require callback/operator reconciliation before another charge.
                            TheftReportPayment.objects.filter(
                                imei=imei, status__in=["created", "pending"], token="", created_at__lt=abandoned_before
                            ).update(status="expired")
                            pending = TheftReportPayment.objects.select_for_update().filter(
                                imei=imei, status__in=["created", "pending"]
                            ).first()
                            if pending:
                                if pending.token:
                                    consume_challenge(challenge)
                                    return _theft_resume_payment(request, pending)
                                errors["general"] = "برای این IMEI یک پرداخت در حال انجام وجود دارد. چند دقیقه بعد دوباره تلاش کنید."
                            else:
                                payment = TheftReportPayment(
                                    imei=imei, customer_name=form_data["reporter_name"], customer_phone=form_data["reporter_phone"],
                                    gateway_setting=gateway, gateway_code=gateway.gateway,
                                    service_amount_toman=(theft_setting["price_toman"] if theft_setting["payment_required"] else Decimal("0")),
                                    reward_amount_toman=reward_amount,
                                    amount_toman=((theft_setting["price_toman"] if theft_setting["payment_required"] else Decimal("0")) + reward_amount),
                                    status="pending", organization=getattr(request, "organization", None),
                                )
                                payment.set_form_payload(payload)
                                payment.save()
                                consume_challenge(challenge)
                    except IntegrityError:
                        errors["general"] = "یک درخواست پرداخت هم‌زمان ثبت شده است؛ از پرداخت تکراری جلوگیری شد."
                    if not errors:
                        callback_url = _public_site_absolute(request, reverse("public_theft_payment_callback", kwargs={"public_id": payment.public_id}))
                        if not callback_url.startswith("https://") and not gateway.sandbox:
                            payment.status = "failed"
                            payment.failure_message = "درگاه واقعی به Callback امن HTTPS نیاز دارد."
                            payment.save(update_fields=["status", "failure_message", "updated_at"])
                            errors["general"] = payment.failure_message
                        else:
                            try:
                                result = start_payment(gateway, payment, callback_url, form_data["reporter_phone"])
                            except GatewayError as exc:
                                payment.failure_message = (exc.message or "شروع پرداخت قطعی نشد.")[:500]
                                payment.response_payload = exc.raw if isinstance(exc.raw, dict) else {"raw": str(exc.raw or "")[:1000]}
                                payment.save(update_fields=["failure_message", "response_payload", "updated_at"])
                                errors["general"] = "شروع پرداخت قطعی نشد. برای جلوگیری از برداشت تکراری چند دقیقه بعد وضعیت را دوباره بررسی کنید."
                            else:
                                payment.token = result.token[:300]
                                payment.authority = result.token[:180] if gateway.gateway == "zarinpal" else ""
                                payment.request_payload = result.safe_request
                                payment.response_payload = result.raw
                                payment.save(update_fields=["token", "authority", "request_payload", "response_payload", "updated_at"])
                                if result.form_action:
                                    return render(request, "billing/payment_redirect.html", {"payment": payment, "form_action": result.form_action, "form_fields": result.form_fields})
                                return redirect(result.redirect_url)
            else:
                with transaction.atomic():
                    report, created = _create_theft_report_from_payload(request, payload)
                    consume_challenge(challenge)
                if created:
                    result = _send_theft_tracking_message(request, report)
                    _notify_theft_superadmins(request, report=report)
                    if not result.success:
                        messages.warning(request, "گزارش ثبت شد، اما ارسال پیامک پیگیری ناموفق بود. کد پیگیری را ذخیره کنید.")
                messages.success(request, f"گزارش ثبت شد. کد پیگیری: {report.tracking_code}")
                return redirect("public_theft_tracking", tracking_code=report.tracking_code)
    theft_error_step = 0
    if any(key in errors for key in ("title", "map_location")):
        theft_error_step = 1
    elif any(key in errors for key in ("imei", "device_model")):
        theft_error_step = 2
    elif any(key in errors for key in ("reporter_name", "national_code", "reporter_phone", "otp_code", "reward_amount_toman")):
        theft_error_step = 3
    elif "terms_accepted" in errors:
        theft_error_step = 4
    return render(request, "public_theft_report.html", {
        "workshop": workshop,
        "errors": errors,
        "form_data": form_data,
        "device_identity": device_identity,
        "device_brands": catalog_brands,
        "catalog_model_map_json": json.dumps(catalog_model_map, ensure_ascii=False),
        "theft_error_step": theft_error_step,
        "catalog_model_suggest_url": reverse("public_catalog_model_suggest"),
        "theft_setting": theft_setting,
        "public_workshop_count": Organization.objects.filter(
            organization_type=Organization.TYPE_WORKSHOP, status__in=["trial", "active"]
        ).count(),
        "public_theft_report_count": ImeiReport.objects.filter(
            report_type=ImeiReport.THEFT, approval_status="approved"
        ).count(),
        "canonical_url": request.build_absolute_uri(reverse("public_theft_report")),
        "site_root": request.build_absolute_uri("/").rstrip("/"),
    })

def _ensure_theft_reward_escrow(payment, report, organization=None):
    reward = Decimal(getattr(payment, "reward_amount_toman", 0) or getattr(report, "reward_amount_toman", 0) or 0)
    if reward <= 0:
        return None
    tenant_schema = (getattr(organization, "schema_name", "") or getattr(connection, "schema_name", "") or "public")[:63]
    organization_id = getattr(organization, "id", None) or getattr(payment, "organization_id", None)
    with public_schema_context():
        escrow, _ = TheftRewardEscrow.objects.update_or_create(
            tenant_schema=tenant_schema, report_id=report.pk,
            defaults={
                "organization_id": organization_id,
                "report_tracking_code": report.tracking_code,
                "imei": report.imei,
                "owner_payment_public_id": str(payment.public_id),
                "reward_amount_toman": reward,
            },
        )
    return escrow


@csrf_exempt
@never_cache
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def public_theft_payment_callback(request, public_id):
    callback = _theft_payment_callback_payload(request)
    payment = get_object_or_404(
        TheftReportPayment.all_objects.select_related("gateway_setting", "report", "renewal_report"),
        public_id=public_id,
    )
    if payment.gateway_code and payment.gateway_code != payment.gateway_setting.gateway:
        logger.error("Theft payment gateway mismatch public_id=%s stored=%s relation=%s", public_id, payment.gateway_code, payment.gateway_setting.gateway)
        payment.reconciliation_required = True
        payment.failure_message = "تنظیم درگاه تراکنش با رکورد اصلی همخوانی ندارد؛ نیازمند بررسی مدیریت است."
        payment.save(update_fields=["reconciliation_required", "failure_message", "updated_at"])
        return render(request, "public_theft_payment_result.html", {
            "success": False,
            "message": "تراکنش برای بررسی امنیتی نگه داشته شد. دوباره پرداخت نکنید.",
            "payment": payment,
        }, status=202)

    if payment.status == "paid" and payment.purpose == "renewal" and payment.renewal_report_id:
        return redirect("public_theft_tracking", tracking_code=payment.renewal_report.tracking_code)
    if payment.status == "paid" and payment.report_id:
        if not payment.notification_sent_at:
            _safe_theft_completion_notifications(request, payment.report, payment=payment)
        return redirect("public_theft_tracking", tracking_code=payment.report.tracking_code)

    TheftReportPayment.all_objects.filter(pk=payment.pk).update(
        callback_payload=callback,
        callback_attempts=F("callback_attempts") + 1,
        last_callback_at=timezone.now(),
        updated_at=timezone.now(),
    )
    payment.refresh_from_db()
    try:
        verified = verify_payment(payment.gateway_setting, payment, callback)
    except GatewayError as exc:
        # A transport/PSP verification error is not proof of failed payment.
        # Keep the transaction pending so a delayed callback or operator retry
        # can reconcile it without inviting the customer to pay twice.
        with transaction.atomic():
            locked = TheftReportPayment.all_objects.select_for_update().get(pk=payment.pk)
            if locked.status != "paid":
                locked.failure_message = (exc.message or "نتیجه پرداخت هنوز از درگاه دریافت نشده است.")[:500]
                locked.response_payload = exc.raw if isinstance(exc.raw, dict) else {"raw": str(exc.raw or "")[:1000]}
                locked.save(update_fields=["failure_message", "response_payload", "updated_at"])
        payment.refresh_from_db()
        return render(
            request,
            "public_theft_payment_result.html",
            {
                "success": False,
                "message": "نتیجه پرداخت قطعی نشد. دوباره پرداخت نکنید؛ همین صفحه یا لینک بازگشت درگاه را مجدداً بررسی کنید.",
                "payment": payment,
            },
            status=202,
        )

    if not verified.success:
        with transaction.atomic():
            locked = TheftReportPayment.all_objects.select_for_update().get(pk=payment.pk)
            if locked.status != "paid":
                locked.status = "failed"
                locked.failure_message = (verified.message or "پرداخت توسط درگاه تأیید نشد.")[:500]
                locked.response_payload = verified.raw or {}
                locked.verified_at = timezone.now()
                locked.save(update_fields=["status", "failure_message", "response_payload", "verified_at", "updated_at"])
        payment.refresh_from_db()
        return render(
            request,
            "public_theft_payment_result.html",
            {"success": False, "message": payment.failure_message, "payment": payment},
            status=400,
        )

    newly_completed = False
    try:
        with transaction.atomic():
            locked = (
                TheftReportPayment.all_objects.select_for_update()
                .select_related("gateway_setting", "report", "renewal_report")
                .get(pk=payment.pk)
            )
            if locked.status == "paid" and (locked.report_id or locked.renewal_report_id):
                report = locked.report or locked.renewal_report
            elif locked.purpose == "renewal":
                report = locked.renewal_report
                if report is None:
                    raise ValidationError("گزارش مربوط به تمدید پیدا نشد.")
                base = max(report.valid_until or timezone.now(), timezone.now())
                report.valid_until = base + timedelta(days=max(locked.renewal_months, 1) * 30)
                report.last_renewed_at = timezone.now()
                report.renewal_reminder_sent_at = None
                report.is_active = report.approval_status == "approved"
                report.save(update_fields=["valid_until", "last_renewed_at", "renewal_reminder_sent_at", "is_active"])
                locked.status = "paid"
                locked.reference_id = str(verified.reference_id or "")[:180]
                locked.sale_reference_id = str(verified.sale_reference_id or "")[:180]
                locked.card_pan = str(verified.card_pan or "")[:80]
                locked.response_payload = verified.raw or {}
                locked.failure_message = ""
                locked.reconciliation_required = False
                locked.verified_at = timezone.now()
                locked.paid_at = timezone.now()
                locked.save(update_fields=["status", "reference_id", "sale_reference_id", "card_pan", "response_payload", "failure_message", "reconciliation_required", "verified_at", "paid_at", "updated_at"])
                newly_completed = True
            else:
                form_payload = locked.get_form_payload()
                report, _created = _create_theft_report_from_payload(request, form_payload, payment=locked)
                locked.status = "paid"
                locked.report = report
                locked.reference_id = str(verified.reference_id or "")[:180]
                locked.sale_reference_id = str(verified.sale_reference_id or "")[:180]
                locked.card_pan = str(verified.card_pan or "")[:80]
                locked.response_payload = verified.raw or {}
                locked.failure_message = ""
                locked.reconciliation_required = False
                locked.verified_at = timezone.now()
                locked.paid_at = timezone.now()
                locked.save(update_fields=[
                    "status", "report", "reference_id", "sale_reference_id", "card_pan",
                    "response_payload", "failure_message", "reconciliation_required",
                    "verified_at", "paid_at", "updated_at",
                ])
                _ensure_theft_reward_escrow(locked, report, getattr(request, "organization", None))
                newly_completed = True
    except (ValidationError, InvalidOperation, ValueError) as exc:
        # The PSP result is successful but the protected form could not be
        # materialized. Keep status pending to block duplicate payment and make
        # the transaction recoverable by a later callback/operator review.
        message = exc.messages[0] if isinstance(exc, ValidationError) and exc.messages else str(exc)
        with transaction.atomic():
            locked = TheftReportPayment.all_objects.select_for_update().get(pk=payment.pk)
            if locked.status != "paid":
                locked.failure_message = f"پرداخت تأیید شد اما ثبت گزارش نیازمند بررسی است: {message}"[:500]
                locked.response_payload = verified.raw or {}
                locked.reference_id = str(verified.reference_id or "")[:180]
                locked.sale_reference_id = str(verified.sale_reference_id or "")[:180]
                locked.card_pan = str(verified.card_pan or "")[:80]
                locked.reconciliation_required = True
                locked.verified_at = timezone.now()
                locked.save(update_fields=[
                    "failure_message", "response_payload", "reference_id", "sale_reference_id",
                    "card_pan", "reconciliation_required", "verified_at", "updated_at",
                ])
        payment.refresh_from_db()
        return render(
            request,
            "public_theft_payment_result.html",
            {
                "success": False,
                "message": "پرداخت تأیید شده است، اما ثبت گزارش به بررسی پشتیبانی نیاز دارد. دوباره پرداخت نکنید.",
                "payment": payment,
            },
            status=202,
        )
    except Exception as exc:
        # Unexpected business/schema failures are recoverable: preserve the PSP
        # evidence, keep the transaction pending (which blocks a second charge),
        # log the traceback server-side and show a deterministic support result.
        logger.exception("Unexpected theft payment finalization failure public_id=%s", public_id)
        with transaction.atomic():
            locked = TheftReportPayment.all_objects.select_for_update().get(pk=payment.pk)
            if locked.status != "paid":
                locked.failure_message = "پرداخت در درگاه تأیید شد اما ثبت گزارش با خطای داخلی متوقف شد؛ نیازمند تطبیق مدیریت است."[:500]
                locked.response_payload = verified.raw or {}
                locked.reference_id = str(verified.reference_id or "")[:180]
                locked.sale_reference_id = str(verified.sale_reference_id or "")[:180]
                locked.card_pan = str(verified.card_pan or "")[:80]
                locked.reconciliation_required = True
                locked.verified_at = timezone.now()
                locked.save(update_fields=[
                    "failure_message", "response_payload", "reference_id", "sale_reference_id",
                    "card_pan", "reconciliation_required", "verified_at", "updated_at",
                ])
        payment.refresh_from_db()
        return render(
            request,
            "public_theft_payment_result.html",
            {
                "success": False,
                "message": "پرداخت شما تأیید شده است. ثبت گزارش برای تطبیق خودکار/مدیریتی نگه داشته شد؛ دوباره پرداخت نکنید.",
                "payment": payment,
            },
            status=202,
        )

    if not newly_completed:
        return redirect("public_theft_tracking", tracking_code=report.tracking_code)
    if payment.purpose == "renewal":
        result = _send_theft_renewed_message(request, report)
        sms_sent = bool(getattr(result, "success", False))
    else:
        sms_sent = _safe_theft_completion_notifications(request, report, payment=payment)
    payment.refresh_from_db()
    return render(request, "public_theft_payment_result.html", {
        "success": True,
        "message": "پرداخت تأیید شد و اعتبار هشدار با موفقیت تمدید شد." if payment.purpose == "renewal" else "پرداخت تأیید و گزارش سرقت با موفقیت ثبت شد.",
        "payment": payment,
        "report": report,
        "sms_sent": sms_sent,
    })

@login_required
@require_http_methods(["POST"])
def report_theft_sighting(request):
    imei = only_digits(request.POST.get("imei", ""))
    if len(imei) != 15:
        return JsonResponse({"ok": False, "message": "IMEI معتبر نیست."}, status=400)
    report = ImeiReport.objects.filter(imei=imei, report_type=ImeiReport.THEFT, is_active=True).filter(Q(valid_until__isnull=True) | Q(valid_until__gt=timezone.now())).order_by("-created_at").first()
    if not report:
        return JsonResponse({"ok": False, "message": "گزارش سرقت فعال پیدا نشد."}, status=404)
    cache_key = f"theft-sighting:{getattr(request.user, 'id', 0)}:{imei}"
    if not cache.add(cache_key, "1", timeout=30):
        return JsonResponse({"ok": True, "message": "این مشاهده لحظاتی قبل ثبت شده است."})
    organization = getattr(request, "organization", None)
    workshop = WorkshopProfile.current()
    workshop_name = (
        getattr(organization, "name", "")
        or workshop.brand_name
        or workshop.name
        or "تعمیرگاه ثبت‌کننده"
    ).strip()
    submitted_note = normalize_digits(request.POST.get("note", "")).strip()
    note = f"تعمیرگاه ثبت‌کننده: {workshop_name}"
    if submitted_note:
        note = f"{note}\n{submitted_note}"
    note = note[:1500]
    sighting = ImeiTheftSighting.objects.create(
        report=report,
        imei=imei,
        source="acceptance_popup",
        note=note,
        repair_code=normalize_digits(request.POST.get("repair_code", "")).strip()[:20],
        operator_user_id=request.user.id,
        operator_name=request.user.get_full_name() or request.user.username,
    )
    _notify_theft_superadmins(request, sighting=sighting)
    return JsonResponse({
        "ok": True,
        "message": f"مشاهده IMEI با نام «{workshop_name}» برای سوپرادمین ثبت شد.",
        "sighting_id": sighting.id,
        "workshop_name": workshop_name,
    })

@require_http_methods(["GET", "POST"])
def public_theft_found(request):
    """Let a finder report an active stolen IMEI without exposing owner data."""
    form_data = {
        "imei": only_digits(request.POST.get("imei") if request.method == "POST" else request.GET.get("imei"))[:15],
        "finder_name": normalize_digits(request.POST.get("finder_name", "")).strip(),
        "finder_phone": normalize_phone(request.POST.get("finder_phone", "")),
        "location_address": normalize_digits(request.POST.get("location_address", "")).strip(),
        "location_note": normalize_digits(request.POST.get("location_note", "")).strip(),
        "latitude": (request.POST.get("latitude", "") or "").strip(),
        "longitude": (request.POST.get("longitude", "") or "").strip(),
        "otp_token": (request.POST.get("otp_token", "") or "").strip(),
        "payout_method": (request.POST.get("payout_method", "") or "").strip(),
        "payout_account": normalize_digits(request.POST.get("payout_account", "")).replace(" ", "").replace("-", "").upper(),
    }
    errors = {}
    submitted = False

    def active_report_for(imei):
        if len(imei or "") != 15:
            return None
        return (
            ImeiReport.objects.filter(
                imei=imei, report_type=ImeiReport.THEFT,
                is_active=True, approval_status="approved",
            )
            .filter(Q(valid_until__isnull=True) | Q(valid_until__gt=timezone.now()))
            .order_by("-created_at")
            .first()
        )

    report = active_report_for(form_data["imei"])
    reward_amount = Decimal(getattr(report, "reward_amount_toman", 0) or 0) if report else Decimal("0")
    if request.method == "POST":
        if len(form_data["imei"]) != 15:
            errors["imei"] = "IMEI باید دقیقاً ۱۵ رقم باشد."
        if len(form_data["finder_name"]) < 3:
            errors["finder_name"] = "نام و نام خانوادگی یابنده را کامل وارد کنید."
        if not re.fullmatch(r"09\d{9}", form_data["finder_phone"] or ""):
            errors["finder_phone"] = "شماره موبایل معتبر وارد کنید."
        if len(form_data["location_note"]) < 8:
            errors["location_note"] = "محل و توضیح کوتاهی از نحوه مشاهده گوشی را وارد کنید."
        latitude = longitude = None
        try:
            latitude = Decimal(form_data["latitude"])
            longitude = Decimal(form_data["longitude"])
            if not (Decimal("24") <= latitude <= Decimal("40") and Decimal("43") <= longitude <= Decimal("64")):
                raise InvalidOperation
        except (InvalidOperation, TypeError):
            errors["map_location"] = "نقطه تقریبی مشاهده را روی نقشه انتخاب کنید."
        if len(form_data["location_address"]) < 5:
            errors["map_location"] = "نشانی محل مشاهده را از روی نقشه دریافت یا دستی کامل کنید."
        challenge = verified_challenge(
            form_data["otp_token"], form_data["finder_phone"], "theft_report"
        ) if form_data["otp_token"] and form_data["finder_phone"] else None
        if not challenge:
            errors["otp_code"] = "شماره موبایل یابنده باید با کد پیامکی تأیید شود."
        if not report:
            errors["imei"] = "برای این IMEI هشدار سرقت فعال پیدا نشد."
        if reward_amount > 0:
            if form_data["payout_method"] not in {"card", "iban"}:
                errors["payout_account"] = "روش دریافت جایزه را انتخاب کنید."
            payout = form_data["payout_account"]
            if form_data["payout_method"] == "card" and not re.fullmatch(r"\d{16}", payout or ""):
                errors["payout_account"] = "شماره کارت باید ۱۶ رقم باشد."
            if form_data["payout_method"] == "iban" and not re.fullmatch(r"IR\d{24}", payout or ""):
                errors["payout_account"] = "شماره شبا باید به شکل IR و ۲۴ رقم باشد."
        cache_key = f"public-theft-finder:{form_data['finder_phone']}:{form_data['imei']}"
        if not errors and not cache.add(cache_key, "1", timeout=60):
            errors["general"] = "این گزارش همین لحظه ثبت شده است؛ نیازی به ارسال دوباره نیست."
        if not errors:
            sighting = ImeiTheftSighting.objects.create(
                report=report,
                imei=form_data["imei"],
                source="manual",
                operator_name=form_data["finder_name"][:180],
                finder_phone=form_data["finder_phone"],
                location_address=form_data["location_address"][:1000],
                latitude=latitude,
                longitude=longitude,
                note=(
                    "گزارش عمومی یابنده\n"
                    f"شرح مشاهده: {form_data['location_note']}"
                )[:1500],
            )
            consume_challenge(challenge)
            if reward_amount > 0 and report:
                tenant_schema = (getattr(getattr(request, "organization", None), "schema_name", "") or getattr(connection, "schema_name", "") or "public")[:63]
                with public_schema_context():
                    escrow = TheftRewardEscrow.objects.filter(tenant_schema=tenant_schema, report_id=report.pk, reward_amount_toman__gt=0).first()
                if escrow is None:
                    source_payment = getattr(report, "payment_transaction", None)
                    if source_payment and getattr(source_payment, "status", "") == "paid":
                        escrow = _ensure_theft_reward_escrow(source_payment, report, getattr(request, "organization", None))
                with public_schema_context():
                    if escrow and escrow.status in {"funded", "claimed"}:
                        escrow.status = "claimed"
                        escrow.finder_sighting_id = sighting.pk
                        escrow.finder_name = form_data["finder_name"][:180]
                        escrow.finder_phone = form_data["finder_phone"][:20]
                        escrow.payout_method = form_data["payout_method"]
                        escrow.set_payout_account(form_data["payout_account"])
                        escrow.claim_note = form_data["location_note"][:1500]
                        escrow.claimed_at = timezone.now()
                        escrow.save(update_fields=["status", "finder_sighting_id", "finder_name", "finder_phone", "payout_method", "payout_account_secret", "payout_account_hint", "claim_note", "claimed_at", "updated_at"])
            _notify_theft_superadmins(request, sighting=sighting)
            submitted = True
    return render(request, "public_theft_found.html", {
        "form_data": form_data,
        "errors": errors,
        "submitted": submitted,
        "reward_available": reward_amount > 0,
        "reward_amount": reward_amount,
    })


def public_theft_tracking(request, tracking_code):
    code = normalize_digits(tracking_code).strip().upper()
    report = get_object_or_404(ImeiReport, tracking_code=code)
    return render(request, "public_theft_tracking.html", {
        "report": report,
        "safe_imei": f"{report.imei[:4]}•••••••{report.imei[-4:]}",
        "theft_setting": _theft_setting_snapshot(),
        "alert_is_valid": report.has_valid_alert,
        "canonical_url": request.build_absolute_uri(),
    })

@require_POST
def public_theft_renew(request, tracking_code):
    code = normalize_digits(tracking_code).strip().upper()
    report = get_object_or_404(ImeiReport, tracking_code=code, report_type=ImeiReport.THEFT)
    theft_setting = _theft_setting_snapshot()
    phone = normalize_phone(request.POST.get("reporter_phone", ""))
    challenge = verified_challenge(request.POST.get("otp_token", ""), phone, "theft_report")
    if phone != normalize_phone(report.reporter_phone) or not challenge:
        messages.error(request, "شماره مالک و کد تأیید معتبر نیست.")
        return redirect("public_theft_tracking", tracking_code=code)
    gateway = PaymentGatewaySetting.platform_active_one()
    if not gateway or not gateway.is_configured or theft_setting["renewal_price_toman"] <= 0:
        messages.error(request, "درگاه یا تعرفه تمدید آماده نیست.")
        return redirect("public_theft_tracking", tracking_code=code)
    with transaction.atomic():
        TheftReportPayment.objects.filter(imei=report.imei, status__in=["created", "pending"], token="", created_at__lt=timezone.now() - timedelta(minutes=20)).update(status="expired")
        pending = TheftReportPayment.objects.select_for_update().filter(imei=report.imei, status__in=["created", "pending"]).first()
        if pending:
            consume_challenge(challenge)
            if pending.token:
                return _theft_resume_payment(request, pending)
            messages.warning(request, "یک پرداخت تمدید در حال آماده‌سازی است؛ کمی بعد دوباره بررسی کنید.")
            return redirect("public_theft_tracking", tracking_code=code)
        payment = TheftReportPayment.objects.create(
            imei=report.imei, customer_name=report.reporter_name, customer_phone=phone,
            gateway_setting=gateway, gateway_code=gateway.gateway, amount_toman=theft_setting["renewal_price_toman"],
            status="pending", purpose="renewal", renewal_report=report,
            renewal_months=theft_setting["renewal_months"], organization=getattr(request, "organization", None),
        )
        payment.set_form_payload({"tracking_code": code})
        payment.save(update_fields=["protected_form_payload", "updated_at"])
        consume_challenge(challenge)
    callback_url = _public_site_absolute(request, reverse("public_theft_payment_callback", kwargs={"public_id": payment.public_id}))
    try:
        result = start_payment(gateway, payment, callback_url, phone)
    except GatewayError as exc:
        payment.failure_message = (exc.message or "شروع پرداخت تمدید انجام نشد.")[:500]
        payment.save(update_fields=["failure_message", "updated_at"])
        messages.error(request, "شروع پرداخت تمدید انجام نشد؛ دوباره پرداخت نکنید و کمی بعد تلاش کنید.")
        return redirect("public_theft_tracking", tracking_code=code)
    payment.token = result.token[:300]
    payment.authority = result.token[:180] if gateway.gateway == "zarinpal" else ""
    payment.request_payload = result.safe_request
    payment.response_payload = result.raw
    payment.save(update_fields=["token", "authority", "request_payload", "response_payload", "updated_at"])
    if result.form_action:
        return render(request, "billing/payment_redirect.html", {"payment": payment, "form_action": result.form_action, "form_fields": result.form_fields})
    return redirect(result.redirect_url)

def public_technician_search(request):
    """Public workshop directory.

    The old route name is kept for backward compatibility, but the public search
    now lists workshops only. Technician profiles remain private/operational and
    are attached to workshops inside the authenticated panels.
    """
    province = normalize_digits(request.GET.get("province", "")).strip()
    city = normalize_digits(request.GET.get("city", "")).strip()
    specialty = normalize_digits(request.GET.get("specialty", "")).strip()
    brand = normalize_digits(request.GET.get("brand", "")).strip()
    device_model = normalize_digits(request.GET.get("model", "")).strip()
    q = normalize_digits(request.GET.get("q", "")).strip()
    sort = (request.GET.get("sort") or "updated").strip()

    organizations = (
        Organization.objects.select_related("owner")
        .filter(organization_type=Organization.TYPE_WORKSHOP, status__in=["trial", "active"])
        .annotate(
            active_technician_count=Count(
                "memberships",
                filter=Q(memberships__role="technician", memberships__status="active"),
                distinct=True,
            ),
            active_member_count=Count(
                "memberships",
                filter=Q(memberships__status="active"),
                distinct=True,
            ),
        )
        .order_by("-updated_at", "name")
    )
    if province:
        organizations = organizations.filter(province=province)
    if city:
        organizations = organizations.filter(city=city)
    if specialty:
        organizations = organizations.filter(
            Q(metadata__specialties__icontains=specialty)
            | Q(metadata__services__icontains=specialty)
            | Q(memberships__user__saas_profile__expertise__icontains=specialty)
        ).distinct()
    for catalog_term in [brand, device_model]:
        if catalog_term:
            organizations = organizations.filter(
                Q(metadata__specialties__icontains=catalog_term)
                | Q(metadata__services__icontains=catalog_term)
                | Q(memberships__user__saas_profile__expertise__icontains=catalog_term)
                | Q(name__icontains=catalog_term)
            ).distinct()
    if q:
        organizations = organizations.filter(
            Q(name__icontains=q)
            | Q(city__icontains=q)
            | Q(province__icontains=q)
            | Q(phone__icontains=only_digits(q))
        )
    workshop_ordering = {
        "updated": ("-updated_at", "name"),
        "newest": ("-created_at", "name"),
        "name": ("name",),
        "city": ("province", "city", "name"),
        "team": ("-active_technician_count", "-active_member_count", "name"),
    }.get(sort, ("-updated_at", "name"))
    organizations = organizations.order_by(*workshop_ordering)

    paginator = Paginator(organizations, 16)
    page_obj = paginator.get_page(request.GET.get("page"))
    organization_rows = list(page_obj.object_list)
    # Read images from each workshop's own tenant schema; never create rows during
    # a public GET and never use a profile belonging to another organization.
    profile_map = _public_workshop_profile_map(organization_rows)
    rows = []
    for org in organization_rows:
        specialties = []
        raw_specialties = (org.metadata or {}).get("specialties") or (org.metadata or {}).get("services") or []
        if isinstance(raw_specialties, str):
            specialties = [x.strip() for x in re.split(r"[,،\n]", raw_specialties) if x.strip()]
        elif isinstance(raw_specialties, (list, tuple)):
            specialties = [str(x).strip() for x in raw_specialties if str(x).strip()]
        if not specialties:
            specialties = list(
                AccountProfile.objects.filter(
                    user__organization_memberships__organization=org,
                    user__organization_memberships__role="technician",
                    user__organization_memberships__status="active",
                    expertise__gt="",
                ).values_list("expertise", flat=True).distinct()[:5]
            )
        rows.append({
            "organization": org,
            "profile": profile_map.get(org.id),
            "specialties": specialties[:6],
        })

    province_options, city_map = province_city_choices()
    provinces = [(item.name, item.name) for item in province_options]
    all_cities = [city for province_cities in city_map.values() for city in province_cities]
    city_map[""] = all_cities
    brand_choices = PlatformCatalogItem.objects.filter(item_type="device_brand", is_active=True).order_by("sort_order", "name")
    canonical_params = {key: value for key, value in {
        "province": province,
        "city": city,
        "brand": brand,
        "model": device_model,
        "specialty": specialty,
    }.items() if value}
    canonical_path = public_workshop_search_path(**canonical_params)
    page_title_bits = ["تعمیرکار موبایل و تعمیرگاه‌های موبایل"]
    if city:
        page_title_bits.append(city)
    elif province:
        page_title_bits.append(province)
    if brand:
        page_title_bits.append(brand)
    if device_model:
        page_title_bits.append(device_model)
    pagination_params = request.GET.copy()
    pagination_params.pop("page", None)
    has_free_query = bool(q or specialty or request.GET.get("page"))
    indexable_local_landing = bool((city or province) and not (brand or device_model))
    directory_indexable = (
        page_obj.paginator.count >= 3
        and not has_free_query
        and not brand
        and not device_model
        and (not (city or province) or indexable_local_landing)
    )
    location_label = city or province or "ایران"
    directory_description = (
        f"فهرست {page_obj.paginator.count} تعمیرگاه فعال تعمیر موبایل در {location_label}. "
        "نشانی، اطلاعات تماس، خدمات و پروفایل هر تعمیرگاه را بررسی و مقایسه کنید."
    )[:320]
    directory_schema = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": f"تعمیرگاه موبایل در {location_label}",
        "numberOfItems": len(rows),
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": page_obj.start_index() + index,
                "name": row["organization"].name,
                "url": request.build_absolute_uri(reverse("public_workshop_detail", kwargs={"public_id": row["organization"].public_id})),
            }
            for index, row in enumerate(rows, 1)
        ],
    }
    branding = PlatformBrandingSetting.current()
    request._iranfixit_platform_branding = branding
    return render(request, "public_technician_search.html", {
        "rows": rows,
        "page_obj": page_obj,
        "pagination_query": pagination_params.urlencode(),
        "filters": {"province": province, "city": city, "specialty": specialty, "brand": brand, "model": device_model, "q": q, "sort": sort},
        "directory_ads": PlatformAdvertisement.objects.filter(
            is_active=True,
            starts_at__lte=timezone.now(),
            target__in=["workshop", "all"],
            display_page__in=["workshops", "all"],
        ).filter(models.Q(ends_at__isnull=True) | models.Q(ends_at__gte=timezone.now())).order_by("-priority", "-created_at")[:4],
        "provinces": provinces,
        "brand_choices": brand_choices,
        "catalog_model_suggest_url": reverse("public_catalog_model_suggest"),
        "city_map_json": json.dumps(city_map, ensure_ascii=False),
        "canonical_url": request.build_absolute_uri(canonical_path),
        "site_root": request.build_absolute_uri("/").rstrip("/"),
        "page_title_text": " | ".join(page_title_bits),
        "directory_description": directory_description,
        "directory_indexable": directory_indexable,
        "directory_schema_json": json.dumps(directory_schema, ensure_ascii=False).replace("<", "\\u003C"),
        "platform_branding": branding,
    })

def _public_profile_website_url(value):
    """Return a safe absolute URL for a workshop website or social handle."""
    value = str(value or "").strip()
    if not value:
        return ""
    domain = r"(?:www\.)?(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}(?::[0-9]{1,5})?(?:[/?#][^\s]*)?"
    if re.fullmatch(r"https?://" + domain, value, flags=re.IGNORECASE):
        return value
    if re.fullmatch(domain, value, flags=re.IGNORECASE):
        return "https://" + value
    handle = value[1:] if value.startswith("@") else value
    if (re.fullmatch(r"[A-Za-z0-9._]{1,30}", handle)
            and not handle.startswith(".") and not handle.endswith(".") and ".." not in handle):
        return f"https://www.instagram.com/{handle}/"
    return ""


def public_workshop_detail(request, public_id):
    organization = get_object_or_404(
        Organization.objects.select_related("owner").annotate(
            active_technician_count=Count(
                "memberships",
                filter=Q(memberships__role="technician", memberships__status="active"),
                distinct=True,
            ),
            active_member_count=Count(
                "memberships",
                filter=Q(memberships__status="active"),
                distinct=True,
            ),
        ),
        public_id=public_id,
        organization_type=Organization.TYPE_WORKSHOP,
        status__in=["trial", "active"],
    )
    profile_map = _public_workshop_profile_map([organization])
    profile = profile_map.get(organization.pk)
    repair_metrics = _public_workshop_metrics(organization)
    meta = organization.metadata or {}
    raw_specialties = meta.get("specialties") or meta.get("services") or []
    if isinstance(raw_specialties, str):
        specialties = [x.strip() for x in re.split(r"[,،\n]", raw_specialties) if x.strip()]
    elif isinstance(raw_specialties, (list, tuple)):
        specialties = [str(x).strip() for x in raw_specialties if str(x).strip()]
    else:
        specialties = []
    technician_qs = (
        AccountProfile.objects.filter(
            user__organization_memberships__organization=organization,
            user__organization_memberships__role="technician",
            user__organization_memberships__status="active",
        )
        .select_related("user")
        .order_by("user__first_name", "user__last_name")
    )
    if not specialties:
        specialties = list(technician_qs.exclude(expertise="").values_list("expertise", flat=True).distinct()[:8])
    technicians = technician_qs[:8]
    map_latitude = (profile.map_lat if profile and profile.map_lat is not None else organization.latitude)
    map_longitude = (profile.map_lng if profile and profile.map_lng is not None else organization.longitude)
    address = ""
    for address_value in (
        getattr(profile, "address_from_map", "") if profile else "",
        getattr(profile, "address", "") if profile else "",
        organization.address,
        getattr(profile, "address_detail", "") if profile else "",
    ):
        address_value = (address_value or "").strip()
        if address_value:
            address = address_value
            break
    map_url = _public_map_url(map_latitude, map_longitude)
    public_phone = organization.phone or (profile.phone if profile else "")
    branding = PlatformBrandingSetting.current()
    request._iranfixit_platform_branding = branding
    area_label = "، ".join(part for part in (organization.city, organization.province) if part)
    if area_label:
        profile_title = f"تعمیر موبایل در {area_label} | {organization.name} | ایران فیکسیت"
    else:
        profile_title = f"پروفایل تعمیرگاه {organization.name} | ایران فیکسیت"
    profile_title = profile_title[:180]
    specialty_text = "، ".join(specialties[:4])
    description_parts = [f"پروفایل تعمیرگاه {organization.name}"]
    if area_label:
        description_parts.append(f"فعال در {area_label}")
    if address:
        description_parts.append(f"نشانی: {address}")
    if public_phone:
        description_parts.append("اطلاعات تماس ثبت‌شده")
    if specialty_text:
        description_parts.append(f"تخصص‌ها: {specialty_text}")
    if repair_metrics.get("acceptance_count"):
        description_parts.append(f"{repair_metrics['acceptance_count']} پذیرش ثبت‌شده")
    if repair_metrics.get("success_rate") is not None:
        description_parts.append(f"نرخ تعمیر موفق {repair_metrics['success_rate']}٪")
    profile_description = (". ".join(description_parts) + ".")[:320]
    cover_url = ""
    logo_url = ""
    if profile and profile.cover_image and profile.cover_image_status == "approved":
        try:
            cover_url = request.build_absolute_uri(profile.cover_image.url)
        except (ValueError, OSError):
            cover_url = ""
    elif branding.default_workshop_cover:
        try:
            cover_url = request.build_absolute_uri(branding.default_workshop_cover.url)
        except (ValueError, OSError):
            cover_url = ""
    if profile and profile.logo_image and profile.logo_image_status == "approved":
        try:
            logo_url = request.build_absolute_uri(profile.logo_image.url)
        except (ValueError, OSError):
            logo_url = ""
    elif branding.default_workshop_logo:
        try:
            logo_url = request.build_absolute_uri(branding.default_workshop_logo.url)
        except (ValueError, OSError):
            logo_url = ""
    local_business_schema = {
        "@context": "https://schema.org",
        "@type": "LocalBusiness",
        "name": organization.name,
        "url": request.build_absolute_uri(reverse("public_workshop_detail", kwargs={"public_id": organization.public_id})),
        "description": profile_description,
    }
    if public_phone:
        local_business_schema["telephone"] = public_phone
    schema_images = [url for url in (cover_url, logo_url) if url]
    if schema_images:
        local_business_schema["image"] = schema_images
    if logo_url:
        local_business_schema["logo"] = logo_url
    postal_address = {"@type": "PostalAddress", "addressCountry": "IR"}
    if address:
        postal_address["streetAddress"] = address
    if organization.city:
        postal_address["addressLocality"] = organization.city
    if organization.province:
        postal_address["addressRegion"] = organization.province
    if address or organization.city or organization.province:
        local_business_schema["address"] = postal_address
    if map_url:
        local_business_schema["geo"] = {
            "@type": "GeoCoordinates",
            "latitude": float(map_latitude),
            "longitude": float(map_longitude),
        }
    area_served = [item for item in (organization.city, organization.province) if item]
    if area_served:
        local_business_schema["areaServed"] = area_served
    if specialties:
        local_business_schema["knowsAbout"] = specialties[:10]
    if profile and profile.website:
        local_business_schema["sameAs"] = [profile.website]
    profile_indexable = bool(area_label and (address or public_phone or specialties))
    canonical_url = request.build_absolute_uri(reverse("public_workshop_detail", kwargs={"public_id": organization.public_id}))
    return render(request, "public_workshop_detail.html", {
        "organization": organization,
        "profile_website_url": _public_profile_website_url(profile.website if profile else ""),
        "profile": profile,
        "specialties": specialties[:10],
        "technicians": technicians,
        "repair_metrics": repair_metrics,
        "address": address,
        "map_url": map_url,
        "public_phone": public_phone,
        "profile_title": profile_title,
        "profile_description": profile_description,
        "local_business_schema_json": json.dumps(local_business_schema, ensure_ascii=False).replace("<", "\\u003C"),
        "profile_cover_url": cover_url,
        "profile_logo_url": logo_url,
        "platform_branding": branding,
        "directory_indexable": profile_indexable,
        "canonical_url": canonical_url,
        "site_root": request.build_absolute_uri("/").rstrip("/"),
    })

def robots_txt(request):
    sitemap_url = request.build_absolute_uri(reverse("public_sitemap"))
    body = "\n".join([
        "User-agent: *",
        "Allow: /$",
        "Allow: /repair-request/",
        "Allow: /auctions/",
        "Allow: /theft-report/",
        "Allow: /workshops/search/",
        "Allow: /blog/",
        "Allow: /register/",
        "Disallow: /admin/",
        "Disallow: /saas-admin/",
        "Disallow: /blog/manage/",
        "Disallow: /panel/",
        "Disallow: /repairs/",
        "Disallow: /billing/",
        "Disallow: /payment/",
        "Disallow: /account/",
        f"Sitemap: {sitemap_url}",
    ])
    return HttpResponse(body, content_type="text/plain; charset=utf-8")

def sitemap_xml(request):
    urls = [
        (reverse("public_home"), "daily", "1.0"),
        (reverse("online_repair_request"), "weekly", "0.9"),
        (reverse("public_auctions"), "daily", "0.8"),
        (reverse("public_theft_report"), "weekly", "0.7"),
        (reverse("public_workshop_search"), "daily", "0.8"),
        (reverse("public_register"), "monthly", "0.7"),
        (reverse("blog:index"), "daily", "0.6"),
    ]
    from blog.models import Article, Category
    for category in Category.objects.filter(
        is_active=True,
        articles__status=Article.Status.PUBLISHED,
        articles__published_at__lte=timezone.now(),
        articles__author__is_active=True,
    ).distinct().only("slug", "updated_at").order_by("pk")[:1000]:
        urls.append((reverse("blog:category", kwargs={"slug": category.slug}), "weekly", "0.5", category.updated_at.date().isoformat()))
    public_articles = Article.objects.filter(
        status=Article.Status.PUBLISHED,
        published_at__lte=timezone.now(),
        category__is_active=True,
        author__is_active=True,
    ).only("slug", "updated_at", "published_at").order_by("pk")[:5000]
    for article in public_articles:
        urls.append((
            reverse("blog:article", kwargs={"slug": article.slug}),
            "monthly",
            "0.7",
            article.updated_at.date().isoformat() if article.updated_at else article.published_at.date().isoformat(),
        ))
    # Only index local pages backed by at least one active workshop. Brand/model
    # filters remain useful for visitors but are intentionally not sitemap landings.
    for link in public_local_seo_links()["city_links"][:8]:
        urls.append((link["href"], "weekly", "0.7"))
    public_workshops = Organization.objects.filter(
        organization_type=Organization.TYPE_WORKSHOP,
        status__in=["trial", "active"],
    ).filter(Q(city__gt="") | Q(province__gt="")).only("public_id", "updated_at").order_by("pk")[:5000]
    for organization in public_workshops:
        urls.append((
            reverse("public_workshop_detail", kwargs={"public_id": organization.public_id}),
            "weekly",
            "0.7",
            organization.updated_at.date().isoformat() if organization.updated_at else None,
        ))
    today = timezone.localdate().isoformat()
    entries = []
    for entry in urls:
        path, frequency, priority = entry[:3]
        lastmod = entry[3] if len(entry) > 3 and entry[3] else today
        location = xml_escape(request.build_absolute_uri(path))
        entries.append(
            f"<url><loc>{location}</loc><lastmod>{lastmod}</lastmod>"
            f"<changefreq>{frequency}</changefreq><priority>{priority}</priority></url>"
        )
    payload = '<?xml version="1.0" encoding="UTF-8"?>' +         '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(entries) + '</urlset>'
    return HttpResponse(payload, content_type="application/xml; charset=utf-8")

def client_ip_address(request):
    forwarded = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    return forwarded or request.META.get("REMOTE_ADDR") or None

__all__ = ['legacy_client_reception', 'panel_url_for_request', 'public_workshop_search_path', 'public_local_seo_links', 'public_home', 'theft_imei_identity', 'public_theft_imei_lookup', '_theft_payment_callback_payload', '_theft_setting_snapshot', '_theft_resume_payment', '_public_site_absolute', '_send_theft_tracking_message', '_send_theft_renewed_message', '_safe_theft_completion_notifications', '_notify_theft_superadmins', '_create_theft_report_from_payload', 'public_theft_report', 'public_theft_payment_callback', 'report_theft_sighting', 'public_theft_found', 'public_theft_tracking', 'public_theft_renew', 'public_technician_search', 'public_workshop_detail', 'robots_txt', 'sitemap_xml', 'client_ip_address']
