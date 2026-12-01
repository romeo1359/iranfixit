"""IMEI/TAC detection, persistence, and API views.

Generated from the former monolithic ``repairs.views`` module.
"""

from .view_support import *
from .security import public_app_cors

def infer_device_from_history(tac):
    """Read an existing identity suggestion without mutating any repository.

    IMEI analysis is a preview step.  It must not create a TAC cache row, bump a
    counter or alter the central catalogue before the acceptance transaction has
    completed successfully.
    """
    cached = TacDeviceIdentity.objects.filter(tac=tac).first()
    if cached:
        return {
            "brand": cached.brand,
            "model": cached.technical_model or cached.marketing_name,
            "marketing_alias": cached.marketing_name,
            "source": cached.source or "tac_cache",
        }
    device = (
        Device.objects.filter(tac=tac).order_by("-id").first()
        or Device.objects.filter(imei__startswith=tac).order_by("-id").first()
    )
    if not device:
        return None
    technical_model = getattr(device, "technical_model", "") or device.model
    marketing_name = getattr(device, "marketing_name", "") or ""
    return {
        "brand": device.brand,
        "model": technical_model,
        "marketing_alias": marketing_name,
        "source": "history",
    }

def price_prediction(tac, brand="", model=""):
    invoices = Invoice.objects.filter(repair__device__imei__startswith=tac)
    if not invoices.exists() and model:
        invoices = Invoice.objects.filter(repair__device__model__icontains=model)
    if not invoices.exists() and brand:
        invoices = Invoice.objects.filter(repair__device__brand__icontains=brand)

    average = invoices.aggregate(avg=Avg("total_cost")).get("avg")
    count = invoices.count()
    if average is None:
        return {"available": False, "average": 0, "count": 0}
    return {"available": True, "average": int(average), "count": count}

def imei_report_payload(imei):
    reports = ImeiReport.objects.filter(imei=imei, is_active=True).order_by("-created_at")
    payload = []
    theft_alert = None
    for report in reports:
        item = {
            "type": report.report_type,
            "label": report.get_report_type_display(),
            "title": report.title,
            "description": (
                f"اطلاعات تماس مالک با رضایت او: {report.reporter_name or 'مالک'}، {report.reporter_phone}"
                if report.report_type == ImeiReport.THEFT and report.workshop_contact_visible and report.reporter_phone
                else (
                    "برای این IMEI گزارش سرقت فعال ثبت شده است. اطلاعات مالک و موقعیت رخداد محرمانه است؛ "
                    "مشاهده را ثبت کنید تا سوپرادمین پیگیری کند."
                    if report.report_type == ImeiReport.THEFT
                    else report.description
                )
            ),
            "date": format_jalali_date(report.created_at),
        }
        payload.append(item)
        if report.report_type == ImeiReport.THEFT and theft_alert is None:
            theft_alert = item
    return payload, theft_alert

def active_repair_payload(imei):
    if not imei or imei == "000000000000000":
        return None
    repair = (
        Repair.objects.filter(device__imei=imei)
        .exclude(status="delivered")
        .select_related("device", "device__customer")
        .order_by("-created_at")
        .first()
    )
    if not repair:
        return None
    status_labels = {
        "received": "پذیرش اولیه",
        "waiting_coordination": "منتظر هماهنگی",
        "waiting_part": "منتظر قطعه",
        "checking": "در حال بررسی",
        "repairing": "در حال تعمیر",
        "done": "آماده تحویل",
        "returned": "مرجوع تعمیر",
        "delivered": "بایگانی",
    }
    return {
        "id": repair.id,
        "code": repair.code,
        "status": repair.status,
        "status_label": status_labels.get(repair.status, repair.status),
        "customer": repair.device.customer.name,
        "phone": repair.device.customer.phone,
    }

def mark_tac_pending_review(tac, brand, model, marketing_name="", sample_imei=""):
    """Keep manual IMEI/TAC assignments reviewable by platform admins.

    External API, bundled catalogue and previously approved manual records stay trusted.
    When a workshop manually pairs a serial/TAC with a model and no trusted record exists,
    it is stored as pending_review so the مرکز کنترل control center can approve or correct it.
    """
    tac = only_digits(tac)[:8]
    brand = (brand or "").strip()
    model = (model or "").strip()
    marketing_name = (marketing_name or "").strip()
    if len(tac) != 8 or not (brand or model or marketing_name):
        return None
    trusted = TacDeviceIdentity.objects.filter(tac=tac, source__in=["external", "catalog", "manual"]).first()
    if trusted:
        return trusted
    obj, _ = TacDeviceIdentity.objects.update_or_create(
        tac=tac,
        defaults={
            "brand": brand,
            "technical_model": model,
            "marketing_name": marketing_name or model,
            "source": "pending_review",
            **({"sample_imei": only_digits(sample_imei)[:15]} if len(only_digits(sample_imei)) >= 15 else {}),
        },
    )
    try:
        canonical = _catalog_identity_match(brand, marketing_name or model)
        imei = only_digits(sample_imei)[:15]
        if canonical:
            with public_schema_context():
                model_item = PlatformCatalogItem.objects.filter(
                    canonical_id=canonical.get("canonical_model_uuid"),
                    item_type="device_model",
                    is_active=True,
                ).first()
                if model_item:
                    platform_tac, created = PlatformTacIdentity.objects.get_or_create(
                        tac=tac,
                        defaults={
                            "model_item": model_item,
                            "sample_imei": imei if len(imei) == 15 else "",
                            "technical_model": model,
                            "source": "pending_review",
                            "lookup_count": 1,
                        },
                    )
                    if not created and platform_tac.source == "pending_review":
                        PlatformTacIdentity.objects.filter(pk=platform_tac.pk).update(
                            model_item=model_item,
                            technical_model=model,
                            lookup_count=F("lookup_count") + 1,
                        )
                    if len(imei) == 15:
                        PlatformImeiIdentity.objects.update_or_create(
                            imei=imei,
                            defaults={
                                "tac": platform_tac,
                                "model_item": model_item,
                                "source": "pending_review",
                            },
                        )
    except Exception:
        logger.exception("Unable to queue manual identity in the shared review bank", extra={"tac": tac})
    return obj

remember_manual_identity_for_review = mark_tac_pending_review

def _catalog_identity_match(brand, model):
    brand = normalize_digits(brand or "").strip()
    model = normalize_catalog_model_name(normalize_digits(model or "").strip(), brand)
    if not brand or not model:
        return None
    try:
        from saas.analytics.catalog import resolve_catalog_item
        match = resolve_catalog_item("device_model", model, parent_name=brand, technical_name=model)
        model_item = match.item
        if not model_item:
            return None
        brand_item = model_item.parent
        canonical_brand = brand_item.name if brand_item else model_item.parent_name
        with public_schema_context():
            active_types = list(PlatformCatalogItem.objects.filter(
                item_type="device_type", is_active=True
            ).values_list("name", flat=True))
            brand_is_active = PlatformCatalogItem.objects.filter(
                item_type="device_brand", is_active=True, name__iexact=canonical_brand
            ).exists()
        canonical_device_type = match_active_device_type(model_item.category, active_types)
        if not canonical_device_type or not brand_is_active:
            return None
        return {
            "brand": canonical_brand,
            "technical_model": model_item.factory_model_name or model_item.name,
            "marketing_name": model_item.name,
            "device_type": canonical_device_type,
            "canonical_model_uuid": str(model_item.canonical_id),
            "canonical_model_key": model_item.canonical_key or "",
        }
    except Exception:
        return None

def lookup_local_imei_identity(imei, *, allow_tenant_history=True):
    """Read the approved local identity layers without mutating them."""
    imei = only_digits(imei)
    tac = imei[:8] if len(imei) == 15 else ""
    if len(tac) != 8:
        return None

    # The platform bank is shared by every tenant and is the primary local
    # fallback. Prefer an exact IMEI observation, then its TAC family.
    try:
        with public_schema_context():
            platform_imei = PlatformImeiIdentity.objects.select_related("model_item", "tac").filter(imei=imei).first()
            platform_tac = None
            if not platform_imei:
                platform_tac = PlatformTacIdentity.objects.select_related("model_item").filter(tac=tac).first()
            platform_identity = platform_imei or platform_tac
            if platform_identity:
                model_item = platform_identity.model_item
                return {
                    "brand": model_item.parent_name,
                    "technical_model": getattr(platform_tac or getattr(platform_imei, "tac", None), "technical_model", "") or model_item.factory_model_name or model_item.name,
                    "marketing_name": model_item.name,
                    "canonical_model_uuid": str(model_item.canonical_id),
                    "canonical_model_key": model_item.canonical_key or "",
                    "origin_source": "platform_imei" if platform_imei else "platform_tac",
                    "trusted": platform_identity.source != "pending_review",
                }
    except Exception:
        logger.exception("Unable to read the shared IMEI/TAC bank", extra={"tac": tac})

    identity = None
    if allow_tenant_history:
        try:
            identity = TacDeviceIdentity.objects.filter(tac=tac).first()
        except Exception:
            identity = None
    if identity:
        raw_model = identity.technical_model or identity.marketing_name
        catalog_match = _catalog_identity_match(identity.brand, identity.marketing_name or raw_model)
        trusted_source = identity.source in {"external", "manual", "catalog"}
        return {
            "brand": (catalog_match or {}).get("brand") or identity.brand,
            "technical_model": (catalog_match or {}).get("technical_model") or raw_model,
            "marketing_name": (catalog_match or {}).get("marketing_name") or identity.marketing_name or raw_model,
            "origin_source": identity.source or "local_db",
            "trusted": bool(trusted_source or catalog_match),
        }

    candidates = [
        load_local_tac_catalog().get(tac),
        TAC_CATALOG.get(tac),
        lookup_bundled_tac(tac),
    ]
    if allow_tenant_history:
        try:
            candidates.append(infer_device_from_history(tac))
        except Exception:
            pass
    for candidate_index, candidate in enumerate(candidates):
        if not candidate:
            continue
        brand = (candidate.get("brand") or "").strip()
        technical_model = (candidate.get("technical_model") or candidate.get("model") or "").strip()
        marketing_name = normalize_catalog_model_name(
            candidate.get("marketing_name") or candidate.get("marketing_alias") or technical_model,
            brand,
        )
        if not brand or not (technical_model or marketing_name):
            continue
        catalog_match = _catalog_identity_match(brand, marketing_name or technical_model)
        source = candidate.get("source") or "local_db"
        bundled_trusted = source in {"bundled_tac", "catalog", "external"} or candidate_index < 3
        return {
            "brand": (catalog_match or {}).get("brand") or brand,
            "technical_model": (catalog_match or {}).get("technical_model") or technical_model or marketing_name,
            "marketing_name": (catalog_match or {}).get("marketing_name") or marketing_name or technical_model,
            "origin_source": source,
            "trusted": bool(catalog_match or bundled_trusted),
        }
    return None

IMEI_DETECTION_SALT = "iranfixit.repair-imei-detection.v1"

IMEI_DETECTION_MAX_AGE_SECONDS = 30 * 60

def build_imei_detection_token(*, imei, brand, technical_model, marketing_name, source,
                               canonical_model_uuid="", canonical_model_key=""):
    imei = only_digits(imei)
    brand = normalize_digits(brand or "").strip()[:160]
    technical_model = normalize_digits(technical_model or "").strip()[:180]
    marketing_name = normalize_catalog_model_name(
        normalize_digits(marketing_name or technical_model or "").strip()[:180],
        brand,
    )
    if len(imei) != 15 or imei == "000000000000000" or not brand or not (technical_model or marketing_name):
        return ""
    return signing.dumps(
        {
            "imei": imei,
            "brand": brand,
            "technical_model": technical_model or marketing_name,
            "marketing_name": marketing_name or technical_model,
            "source": str(source or "unknown"),
            "canonical_model_uuid": str(canonical_model_uuid or ""),
            "canonical_model_key": str(canonical_model_key or "")[:240],
        },
        salt=IMEI_DETECTION_SALT,
        compress=True,
    )

def load_imei_detection_token(token, expected_imei=""):
    token = str(token or "").strip()
    if not token:
        return None
    try:
        payload = signing.loads(
            token,
            salt=IMEI_DETECTION_SALT,
            max_age=IMEI_DETECTION_MAX_AGE_SECONDS,
        )
    except (signing.BadSignature, signing.SignatureExpired, TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    imei = only_digits(payload.get("imei"))
    if expected_imei and imei != only_digits(expected_imei):
        return None
    brand = normalize_digits(payload.get("brand") or "").strip()[:160]
    technical_model = normalize_digits(payload.get("technical_model") or "").strip()[:180]
    marketing_name = normalize_catalog_model_name(
        normalize_digits(payload.get("marketing_name") or technical_model or "").strip()[:180],
        brand,
    )
    source = str(payload.get("source") or "unknown")
    if len(imei) != 15 or imei == "000000000000000" or not brand or not (technical_model or marketing_name):
        return None
    return {
        "imei": imei,
        "brand": brand,
        "technical_model": technical_model or marketing_name,
        "marketing_name": marketing_name or technical_model,
        "source": source,
        "canonical_model_uuid": str(payload.get("canonical_model_uuid") or ""),
        "canonical_model_key": str(payload.get("canonical_model_key") or "")[:240],
    }

def ensure_identity_in_platform_catalog(brand, technical_model, marketing_name=""):
    """Resolve an already-approved catalog identity without mutating Superadmin data.

    Kept for backwards-compatible callers. Reception/IMEI lookup must never create
    an active brand or model as a side effect.
    """
    brand = normalize_digits(brand or "").strip()[:160]
    technical_model = normalize_digits(technical_model or "").strip()[:180]
    marketing_name = normalize_catalog_model_name(
        normalize_digits(marketing_name or technical_model or "").strip()[:180],
        brand,
    )
    canonical = _catalog_identity_match(brand, marketing_name or technical_model) or {}
    return canonical.get("brand") or brand, canonical.get("marketing_name") or marketing_name or technical_model

def persist_imei_identity_after_acceptance(detection_payload, organization=None):
    """Persist a verified identity only when it maps to an approved active catalog model.

    Unknown API/manual identities are kept in the tenant review bank and never
    create/activate Superadmin catalog rows from the reception screen.
    """
    if not detection_payload:
        return None
    imei = only_digits(detection_payload.get("imei"))
    raw_brand = normalize_digits(detection_payload.get("brand") or "").strip()[:160]
    raw_technical = normalize_digits(detection_payload.get("technical_model") or "").strip()[:180]
    raw_model = normalize_catalog_model_name(
        normalize_digits(detection_payload.get("marketing_name") or raw_technical or "").strip()[:180],
        raw_brand,
    )
    tac = imei[:8] if len(imei) == 15 else ""
    canonical = _catalog_identity_match(raw_brand, raw_model or raw_technical)
    if not canonical:
        if tac:
            mark_tac_pending_review(tac, raw_brand, raw_technical, raw_model, sample_imei=imei)
        return {
            "brand": raw_brand,
            "model": raw_model or raw_technical,
            "canonical_model_uuid": "",
            "canonical_model_key": "",
            "pending_review": True,
        }

    brand = canonical["brand"]
    model = canonical["marketing_name"]
    technical_model = bounded_device_text(canonical.get("technical_model") or raw_technical or model, 180)
    source = str(detection_payload.get("source") or "external")
    db_source = "external" if source in {"external", "api", "cache_l1", "cache_l2"} else "catalog"
    if tac:
        with public_schema_context():
            model_item = PlatformCatalogItem.objects.filter(
                canonical_id=canonical["canonical_model_uuid"], item_type="device_model", is_active=True
            ).first()
            if model_item:
                priority = {"pending_review": 0, "history": 1, "catalog": 2, "manual": 3, "external": 4}
                tac_obj = PlatformTacIdentity.objects.select_related("model_item").filter(tac=tac).first()
                if tac_obj:
                    updates = {"lookup_count": F("lookup_count") + 1}
                    if imei and not tac_obj.sample_imei:
                        updates["sample_imei"] = imei
                    if priority.get(db_source, 0) >= priority.get(tac_obj.source, 0):
                        updates.update(model_item=model_item, technical_model=technical_model, source=db_source)
                    PlatformTacIdentity.objects.filter(pk=tac_obj.pk).update(**updates)
                    tac_obj.refresh_from_db()
                else:
                    tac_obj = PlatformTacIdentity.objects.create(
                        tac=tac, model_item=model_item, sample_imei=imei,
                        technical_model=technical_model, source=db_source, lookup_count=1,
                    )
                imei_obj = PlatformImeiIdentity.objects.filter(imei=imei).first()
                if imei_obj:
                    imei_updates = {"lookup_count": F("lookup_count") + 1, "tac": tac_obj}
                    if priority.get(db_source, 0) >= priority.get(imei_obj.source, 0):
                        imei_updates.update(model_item=model_item, source=db_source)
                    if organization and getattr(organization, "pk", None):
                        imei_updates["last_organization_id"] = organization.pk
                    PlatformImeiIdentity.objects.filter(pk=imei_obj.pk).update(**imei_updates)
                else:
                    PlatformImeiIdentity.objects.create(
                        imei=imei, tac=tac_obj, model_item=model_item, source=db_source,
                        lookup_count=1, last_organization_id=getattr(organization, "pk", None),
                    )
        TacDeviceIdentity.remember(tac, brand, technical_model, model, source=db_source, sample_imei=imei)
        transaction.on_commit(lambda: cache_identity(imei, {
            "brand": brand, "technical_model": technical_model, "marketing_name": model,
            "origin_source": db_source, "trusted": True,
        }))
    return {
        "brand": brand,
        "model": model,
        "device_type": canonical.get("device_type", ""),
        "canonical_model_uuid": canonical.get("canonical_model_uuid", ""),
        "canonical_model_key": canonical.get("canonical_model_key", ""),
    }

def persist_imei_identity_from_online_lookup(imei, resolved, organization=None):
    """Store API-verified IMEI identity immediately, even if acceptance stops."""
    if not resolved:
        return None
    imei = only_digits(imei)
    if len(imei) != 15 or imei == IMEI_OFF_VALUE:
        return None
    payload = {
        "imei": imei,
        "brand": resolved.get("brand") or "",
        "technical_model": resolved.get("technical_model") or resolved.get("model") or "",
        "marketing_name": resolved.get("marketing_name") or resolved.get("model") or resolved.get("technical_model") or "",
        "source": "external",
    }
    return persist_imei_identity_after_acceptance(payload, organization=organization)

def _anonymized_imei_history_payload(imei):
    """Return only pseudonymous technical history for the intake interface."""
    from .imei_history import latest_imei_history

    return [
        {
            "device": row.device_label,
            "problem": row.issue_label or "عیب مرکزی ثبت نشده",
            "date": format_jalali_date(row.occurred_at),
            "status": row.status_label,
            "result": row.result_label,
        }
        for row in latest_imei_history(imei, limit=3)
    ]


@public_app_cors
def imei_analyze(request):
    online_scope = request.GET.get("scope") in {"online", "auction"}
    validation = validate_imei(request.GET.get("imei"))
    trace = ImeiFlowTrace()
    provider_diagnostics = {"status": "not_checked", "message": "سرویس آنلاین بررسی نشد.", "attempted": 0, "providers": 0}
    if not validation.ok:
        trace.validation = "failed"
        trace.result = "error"
        return JsonResponse(
            {
                "ok": False,
                "valid": False,
                "code": validation.code,
                "message": validation.message,
                "flow": trace.as_dict(),
            },
            status=400,
        )

    imei = validation.imei
    # The intake page can fetch history independently from the potentially slow
    # external TAC/model providers. Never expose it to public/online flows.
    if request.GET.get("history_only") == "1":
        organization = getattr(request, "organization", None)
        if not (
            getattr(getattr(request, "user", None), "is_authenticated", False)
            and organization
            and getattr(organization, "organization_type", "") == "workshop"
        ):
            return JsonResponse({"ok": False, "message": "دسترسی فقط از پنل تعمیرگاه مجاز است."}, status=403)
        try:
            return JsonResponse({"ok": True, "imei": imei, "previous_repairs": _anonymized_imei_history_payload(imei)})
        except Exception:
            logger.exception("Unable to load anonymized cross-tenant IMEI repair history")
            return JsonResponse({"ok": False, "message": "بارگذاری سابقه IMEI موقتاً ممکن نیست."}, status=503)

    trace.validation = "ok"
    if validation.mode == "manual_off":
        trace.l1 = trace.l2 = trace.api = trace.local = "skipped"
        trace.result = "manual_required"
        return JsonResponse(
            {
                "ok": True,
                "valid": True,
                "code": validation.code,
                "imei": imei,
                "tac": "",
                "brand": "",
                "model": "",
                "technical_model": "",
                "marketing_name": "",
                "source": "manual",
                "origin_source": "manual_off",
                "trusted": False,
                "manual_required": True,
                "detection_token": "",
                "price_prediction": {"available": False, "average": 0, "count": 0},
                "reports": [],
                "theft_alert": None,
                "active_repair": None,
                "previous_repairs": [],
                "message": validation.message,
                "flow": trace.as_dict(),
            }
        )

    tac = imei[:8]
    resolved = imei_l1_get(tac)
    # Public/auction flows may only advance with a verified identity.  An old
    # tenant-history suggestion in cache must not short-circuit the provider
    # and the shared/bundled TAC repositories.
    if online_scope and resolved and not resolved.get("trusted"):
        resolved = None
    source = "cache_l1" if resolved else ""
    if resolved:
        trace.l1 = "hit"
        trace.l2 = trace.api = trace.local = "skipped"
    else:
        trace.l1 = "miss"
        resolved = imei_l2_get(tac)
        if online_scope and resolved and not resolved.get("trusted"):
            resolved = None
        source = "cache_l2" if resolved else ""
        if resolved:
            trace.l2 = "hit"
            trace.api = trace.local = "skipped"
            imei_l1_set(tac, resolved)
        else:
            trace.l2 = "miss"
            external_lookup = lookup_tac_external(imei, with_diagnostics=True)
            if isinstance(external_lookup, tuple):
                external_match, provider_diagnostics = external_lookup
            else:  # Compatibility for tests or custom wrappers returning only the result.
                external_match = external_lookup
                provider_diagnostics = {
                    "status": "success" if external_match else "no_match",
                    "message": "سرویس آنلاین بررسی شد.",
                    "attempted": 1,
                    "providers": 1,
                }
            if external_match:
                trace.api = "success"
                trace.attempts = int(external_match.get("lookup_attempts") or 1)
                source = "api"
                resolved = {
                    "brand": external_match["brand"],
                    "technical_model": external_match.get("technical_model") or external_match.get("model") or "",
                    "marketing_name": normalize_catalog_model_name(
                        external_match.get("marketing_name") or external_match.get("marketing_alias") or external_match.get("model") or "",
                        external_match["brand"],
                    ),
                    "origin_source": "external",
                    "trusted": True,
                }
                cache_identity(tac, resolved)
                # External data is advisory only.  It is never promoted into
                # the central catalog during lookup.
                trace.local = "skipped"
            else:
                trace.api = "failed"
                trace.attempts = int(getattr(settings, "IMEI_TAC_LOOKUP_ATTEMPTS", 3) or 3)
                local_match = lookup_local_imei_identity(imei, allow_tenant_history=not online_scope)
                if local_match:
                    trace.local = "success"
                    source = "local_db"
                    resolved = local_match
                    cache_identity(tac, resolved, l2_ttl=3600 if not resolved.get("trusted") else None)
                else:
                    trace.local = "miss"
                    source = "manual"

    brand = (resolved or {}).get("brand", "")
    technical_model = (resolved or {}).get("technical_model", "")
    marketing_name = normalize_catalog_model_name(
        (resolved or {}).get("marketing_name") or technical_model,
        brand,
    )
    trusted = bool((resolved or {}).get("trusted"))
    origin_source = (resolved or {}).get("origin_source", "unknown")
    display_model = marketing_name or technical_model
    # A local observation may be awaiting source-level approval while its brand/model
    # already resolves exactly to the canonical platform catalogue. In reception this
    # is strong enough to select the canonical model automatically: the server signs
    # the exact IMEI + canonical model pair, while genuinely ambiguous history still
    # remains a manual confirmation.
    catalog_match = _catalog_identity_match(brand, display_model) if brand and display_model else None
    if catalog_match:
        # Return the canonical catalogue spelling, not the raw historical text.
        # This makes the reception select boxes land on the real existing options
        # (e.g. Samsung / Galaxy S21 Ultra 5G) instead of creating a temporary one.
        brand = catalog_match.get("brand") or brand
        technical_model = catalog_match.get("technical_model") or technical_model or display_model
        marketing_name = catalog_match.get("marketing_name") or marketing_name or display_model
        display_model = marketing_name or technical_model
    auto_selectable = bool(catalog_match)
    detection_token = ""
    if auto_selectable and brand and display_model:
        detection_token = build_imei_detection_token(
            imei=imei,
            brand=brand,
            technical_model=technical_model or display_model,
            marketing_name=display_model,
            source=origin_source,
            canonical_model_uuid=(catalog_match or resolved or {}).get("canonical_model_uuid", ""),
            canonical_model_key=(catalog_match or resolved or {}).get("canonical_model_key", ""),
        )

    prediction = {"available": False, "average": 0, "count": 0}
    reports, theft_alert, active_repair, previous_repairs = [], None, None, []
    if not online_scope:
        reports, theft_alert = imei_report_payload(imei)
        organization = getattr(request, "organization", None)
        workshop_authorized = bool(
            request.user.is_authenticated
            and organization
            and getattr(organization, "organization_type", "") == "workshop"
        )
        if workshop_authorized:
            prediction = price_prediction(tac, brand, display_model) if tac else prediction
            active_repair = active_repair_payload(imei)
            try:
                previous_repairs = _anonymized_imei_history_payload(imei)
            except Exception:
                logger.exception("Unable to load anonymized cross-tenant IMEI repair history")
                previous_repairs = []

    if resolved:
        trace.result = "trusted" if trusted else ("catalog_matched" if catalog_match else "manual_confirmation")
    else:
        trace.result = "manual_required"
    code_map = {
        "cache_l1": "CACHE_L1_HIT",
        "cache_l2": "CACHE_L2_HIT",
        "api": "API_SUCCESS",
        "local_db": "LOCAL_DB_SUCCESS",
        "manual": "MANUAL_REQUIRED",
    }
    if source == "cache_l1":
        message = "مدل از کش سریع سامانه بازیابی شد."
    elif source == "cache_l2":
        message = "مدل از کش اشتراکی سامانه بازیابی شد و کش سریع به‌روزرسانی شد."
    elif source == "api":
        message = "برند و مدل از API شناسایی شد. فقط اگر همین مدل در داده‌های پایه فعال باشد، خودکار انتخاب می‌شود؛ پذیرش هیچ مدل تازه‌ای به کاتالوگ اضافه نمی‌کند."
    elif source == "local_db" and trusted:
        message = "API پاسخ معتبر نداد؛ مدل از دیتابیس محلی تأییدشده بازیابی و خودکار انتخاب شد."
    elif source == "local_db" and catalog_match:
        message = "مدل از سوابق محلی پیدا شد و با مخزن مرکزی تطبیق قطعی داشت؛ برند و مدل خودکار انتخاب شد."
    elif source == "local_db":
        message = "یک پیشنهاد مبهم از سوابق محلی پیدا شد؛ برند والد و مدل همان برند را تأیید کنید."
    else:
        provider_status = provider_diagnostics.get("status")
        if provider_status in {"key_required", "not_configured", "auth_required", "captcha_challenge"}:
            message = provider_diagnostics.get("message") or "سرویس آنلاین IMEI به تنظیمات معتبر نیاز دارد."
        else:
            message = "هیچ نتیجه قابل‌اعتمادی پیدا نشد؛ برند والد و مدل همان برند را از مخزن واحد انتخاب کنید."

    return JsonResponse(
        {
            "ok": True,
            "valid": True,
            "code": code_map[source],
            "imei": imei,
            "tac": tac,
            "brand": brand,
            "model": display_model,
            "technical_model": technical_model,
            "marketing_name": marketing_name,
            "device_type": (catalog_match or {}).get("device_type", ""),
            "source": source,
            "origin_source": origin_source,
            "provider_verified": bool(trusted),
            "trusted": bool(detection_token),
            "auto_selected": bool(detection_token),
            "verification_level": "verified" if trusted else ("catalog_match" if catalog_match else "manual"),
            "manual_required": not bool(detection_token),
            "detection_token": detection_token,
            "price_prediction": prediction,
            "reports": reports,
            "theft_alert": theft_alert,
            "active_repair": active_repair,
            "previous_repairs": previous_repairs,
            "message": message,
            "provider": provider_diagnostics,
            "flow": trace.as_dict(),
        }
    )

__all__ = ['infer_device_from_history', 'price_prediction', 'imei_report_payload', 'active_repair_payload', 'mark_tac_pending_review', 'remember_manual_identity_for_review', '_catalog_identity_match', 'lookup_local_imei_identity', 'IMEI_DETECTION_SALT', 'IMEI_DETECTION_MAX_AGE_SECONDS', 'build_imei_detection_token', 'load_imei_detection_token', 'ensure_identity_in_platform_catalog', 'persist_imei_identity_after_acceptance', 'persist_imei_identity_from_online_lookup', 'imei_analyze']
