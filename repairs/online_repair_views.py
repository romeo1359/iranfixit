"""Online repair intake, tracking, offers, and customer review.

Generated from the former monolithic ``repairs.views`` module.
"""

import re
from contextlib import contextmanager

from django.core.exceptions import ImproperlyConfigured, ValidationError as DjangoValidationError
from django.db import connection, transaction

from .view_support import *
from .imei_views import *
from .repair_services import *
from .repair_flow_views import *
from .models import OnlineRepairLeadIssue
from saas.analytics.catalog import resolve_catalog_item
from saas.models import CourierDeliveryMission, PlatformCatalogItem, WorkshopOutsourceJob
from saas.services import operational_schema_for_organization, public_schema_context


@contextmanager
def _online_marketplace_schema_context():
    """Use the same controlled tenant schema that receives public online leads.

    Repairs are tenant-installed, so ``all_objects`` only bypasses row filters;
    it does not cross PostgreSQL schemas. Public leads and marketplace offers
    live in the default organization's operational schema.
    """
    if not getattr(settings, "ENABLE_DJANGO_TENANTS", False) or connection.vendor != "postgresql":
        yield
        return
    with public_schema_context():
        default_org = Organization.objects.filter(is_default=True).only("id", "schema_name").first()
    if not default_org:
        raise ImproperlyConfigured("پایگاه دادهٔ مرکزی بازار تعمیرات آنلاین تنظیم نشده است.")
    schema_name = operational_schema_for_organization(default_org) or default_org.schema_name
    if not schema_name:
        raise ImproperlyConfigured("شِمای مرکزی بازار تعمیرات آنلاین پیدا نشد.")
    with tenant_schema_context(schema_name):
        yield


def _normalize_online_tracking_code(value):
    raw = normalize_digits(value or "").strip().upper()
    match = re.search(r"(IFR|EST)\s*-?\s*([A-HJ-NP-Z2-9]{12})", raw)
    return f"{match.group(1)}-{match.group(2)}" if match else raw


def _tracking_outsource_job(repair):
    """Return the source-side outsource record without exposing its counterpart."""
    if not getattr(repair, "organization_id", None) or not getattr(repair, "pk", None):
        return None
    with public_schema_context():
        return (
            WorkshopOutsourceJob.objects.filter(
                source_organization_id=repair.organization_id,
                source_repair_id=repair.pk,
            )
            .exclude(status="cancelled")
            .only("id", "status")
            .first()
        )

def issue_catalog_context():
    categories = (
        RepairIssueCategory.objects.filter(is_active=True)
        .prefetch_related("options")
        .order_by("sort_order", "title")
    )
    return [
        {
            "id": category.id,
            "title": category.title,
            "icon": category.icon,
            "options": list(category.options.filter(is_active=True).order_by("sort_order", "title")),
        }
        for category in categories
    ]


def _public_repair_price_examples_uncached():
    """Return privacy-safe, recent price ranges from eligible customer repairs.

    Only PII-free platform observations are queried. Sparse categories are
    intentionally omitted so that one or two invoices cannot be presented as
    a representative public price range.
    """
    from datetime import timedelta

    from django.core.cache import cache
    from django.db.models import Count, Max
    from django.utils import timezone
    from saas.analytics.pricing import repair_price_statistics
    from saas.models import PlatformRepairObservation
    from saas.services import public_schema_context

    cache_key = "public_repair_price_examples_v2_model_issue"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    cutoff = timezone.now() - timedelta(days=730)
    with public_schema_context():
        price_groups = list(
            PlatformRepairObservation.objects.filter(
                is_eligible=True,
                canonical_issue__isnull=False,
                canonical_model__isnull=False,
                gross_price__gt=0,
                occurred_at__gte=cutoff,
            )
            .values(
                "canonical_brand__canonical_id",
                "canonical_brand__name",
                "canonical_model__canonical_id",
                "canonical_model__name",
                "canonical_issue__canonical_id",
                "canonical_issue__name",
            )
            .annotate(sample_count=Count("id"), last_seen=Max("occurred_at"))
            .filter(sample_count__gte=8)
            .order_by("-sample_count", "canonical_brand__name", "canonical_model__name", "canonical_issue__name")[:12]
        )

    rows = []
    for group in price_groups:
        stats = repair_price_statistics(
            brand=str(group["canonical_brand__canonical_id"] or ""),
            model=str(group["canonical_model__canonical_id"]),
            issue=str(group["canonical_issue__canonical_id"]),
            date_from=cutoff,
            minimum_sample=8,
            sample_limit=400,
        )
        low = stats.get("p20") or stats.get("min")
        high = stats.get("p80") or stats.get("max")
        if not low or not high or int(stats.get("count") or 0) < 8:
            continue
        rows.append({
            "brand_name": group["canonical_brand__name"] or "",
            "model_name": group["canonical_model__name"] or "",
            "issue_name": group["canonical_issue__name"],
            "min": low,
            "max": high,
            "sample_count": stats.get("total_count") or group["sample_count"],
            "last_seen": group["last_seen"],
        })

    cache.set(cache_key, rows, 60 * 60 * 6)
    return rows


def _public_repair_price_examples():
    import logging

    try:
        return _public_repair_price_examples_uncached()
    except Exception:
        logging.getLogger(__name__).exception("Public repair price range data unavailable")
        return []


def _public_repair_request_proof():
    """Cached public proof points built only from verified requests and public workshops."""
    from django.core.cache import cache

    cache_key = "iranfixit:public-repair-request-proof:v1"
    cached = cache.get(cache_key)
    if isinstance(cached, dict):
        return cached

    # Drafts and OTP-pending leads are not counted as submitted requests.
    with _online_marketplace_schema_context():
        request_count = OnlineRepairLead.all_objects.exclude(
            status__in=["draft", "otp_sent"]
        ).count()

    workshops = []
    try:
        with public_schema_context():
            public_orgs = list(
                Organization.objects.filter(
                    organization_type=Organization.TYPE_WORKSHOP,
                    status__in=["trial", "active"],
                )
                .exclude(name="")
                .order_by("-updated_at", "name")[:4]
            )
        for organization in public_orgs:
            workshops.append({
                "name": organization.name,
                "city": (organization.city or "").strip(),
                "url": reverse("public_workshop_detail", kwargs={"public_id": organization.public_id}),
            })
    except Exception:
        logger.exception("Could not prepare public workshop proof for repair request page")

    result = {"request_count": request_count, "workshops": workshops}
    cache.set(cache_key, result, 600)
    return result

def create_repair_from_online_lead(request, lead):
    if getattr(request, "organization", None):
        limit_state = repair_acceptance_limit_state(request.organization)
        if not limit_state.get("allowed"):
            messages.error(request, f"سقف پذیرش ماهانه پلن فعلی تکمیل شده است. سقف این پلن {limit_state.get('limit', 0)} پذیرش در ماه است.")
            return None
    workshop = WorkshopProfile.current()
    selected_options = lead.issue_options.select_related("category").all()
    if not lead.lead_issues.exists():
        selected_options = RepairIssueOption.objects.filter(id__in=lead.issue_option_ids).select_related("category")
    issue_titles = [item.title for item in selected_options]
    if lead.issues_text:
        for part in re.split(r"[،,\n]+", lead.issues_text):
            item = part.strip()
            if item and item not in issue_titles:
                issue_titles.append(item)
    issue_display = "، ".join(issue_titles) or "درخواست بررسی عمومی"

    with transaction.atomic():
        customer, _ = Customer.objects.get_or_create(
            phone=lead.phone,
            defaults={
                "name": lead.customer_name,
                "gender": "male",
                "address": lead.address or lead.pickup_address,
            },
        )
        changed = False
        if lead.customer_name and customer.name != lead.customer_name:
            customer.name = lead.customer_name
            changed = True
        merged_address = lead.address or lead.pickup_address
        if merged_address and customer.address != merged_address:
            customer.address = merged_address
            changed = True
        if changed:
            customer.save(update_fields=["name", "address"])

        public_model_name = (getattr(lead, "device_marketing_name", "") or "").strip()
        technical_model_name = (lead.device_model or "").strip()
        device_imei = normalize_imei_for_storage(lead.imei)
        device = Device.objects.create(
            customer=customer,
            imei=device_imei,
            tac=(device_imei[:8] if device_imei and len(device_imei) >= 8 else ""),
            brand=lead.device_brand or "نامشخص",
            model=public_model_name or technical_model_name or "نامشخص",
            technical_model=technical_model_name or public_model_name or "",
            marketing_name=public_model_name or technical_model_name or "",
            canonical_model_uuid=lead.canonical_model_uuid,
            canonical_model_key=lead.canonical_model_key,
        )
        if device.tac:
            mark_tac_pending_review(device.tac, device.brand, device.technical_model or device.model, device.marketing_name or device.model)

        problem_parts = [
            "منبع پذیرش: پذیرش آنلاین",
            f"عیب اعلام شده: {issue_display}",
            f"مدل فنی ثبت‌شده: {technical_model_name or 'نامشخص'}",
            f"نام تجاری گوشی: {public_model_name or 'ثبت نشده'}",
            f"استان مشتری: {lead.province}",
            f"شهر/شهرستان مشتری: {lead.city}",
            f"روش ارسال به تعمیرگاه: {lead.get_delivery_method_display()}",
        ]
        if lead.delivery_method == "courier":
            problem_parts.extend([
                f"آدرس دریافت پیک: {lead.pickup_address}",
                f"تاریخ دریافت پیک: {lead.pickup_date}",
                f"ساعت دریافت پیک: {lead.pickup_time}",
                f"کرایه پیک آنلاین: {int(lead.pickup_fee_amount):,}",
                f"سیاست کرایه پیک: {lead.get_pickup_fee_policy_display()}",
            ])
        if lead.note:
            problem_parts.append(f"توضیح مشتری: {lead.note}")
        repair = Repair.objects.create(device=device, problem="\n".join(problem_parts), status="received", repair_result="pending")
        linked_titles = set()
        for link in lead.lead_issues.select_related("issue_option"):
            linked_titles.add(link.title_snapshot)
            RepairIssueCost.objects.create(
                repair=repair,
                title=link.title_snapshot,
                canonical_issue_uuid=link.canonical_issue_uuid,
                canonical_issue_key=link.canonical_issue_key,
            )
        for title in issue_titles:
            if title in linked_titles:
                continue
            canonical_issue = resolve_catalog_item("customer_issue", title).item
            RepairIssueCost.objects.create(
                repair=repair,
                title=title,
                canonical_issue_uuid=getattr(canonical_issue, "canonical_id", None),
                canonical_issue_key=getattr(canonical_issue, "canonical_key", "") or "",
            )
        invoice = Invoice.objects.create(repair=repair, total_cost=Decimal("0"))
        customer_request = CustomerRepairRequest.objects.create(
            repair=repair,
            courier_requested=(lead.delivery_method == "courier"),
            pickup_fee_amount=lead.pickup_fee_amount if lead.delivery_method == "courier" else Decimal("0"),
            pickup_fee_policy=lead.pickup_fee_policy,
            pickup_fee_payment_status=("pending" if lead.delivery_method == "courier" and lead.pickup_fee_amount > 0 else "not_required"),
            pickup_address=lead.pickup_address,
            pickup_address_map=getattr(lead, "pickup_address_map", ""),
            pickup_address_detail=getattr(lead, "pickup_address_detail", ""),
            pickup_date=lead.pickup_date,
            pickup_time=lead.pickup_time,
            pickup_lat=lead.pickup_lat,
            pickup_lng=lead.pickup_lng,
            pickup_eta_minutes=30 if lead.delivery_method == "courier" else 0,
            note=lead.note,
        )
        lead.status = "converted"
        lead.otp_verified_at = timezone.now()
        lead.secretary_followup_required = False
        lead.created_repair = repair
        lead.save(update_fields=["status", "otp_verified_at", "secretary_followup_required", "created_repair", "updated_at"])

        log_internal_notification_once(
            repair,
            "online_request_verified",
            f"پذیرش آنلاین جدید تایید شد. مشتری: {customer.name} | موبایل: {customer.phone} | عیب: {issue_display}",
            customer_review_url(request, repair),
        )
        queue_sms_from_template(request, repair, "repair_received", kind="repair_received_sms", force=True)
        if customer_request.courier_requested:
            log_internal_notification_once(
                repair,
                "courier_requested",
                f"پذیرش آنلاین قبض {repair.code} درخواست پیک دارد. آدرس: {customer_request.pickup_address} | کرایه: {money_display(customer_request.pickup_fee_amount)} تومان",
                customer_review_url(request, repair),
            )
            if customer_request.pickup_fee_payment_status == "pending":
                log_internal_notification_once(
                    repair,
                    "pickup_fee_pending",
                    f"قبض {repair.code} بعد از پذیرش آنلاین نیازمند پرداخت کرایه پیک است.",
                    customer_review_url(request, repair),
                )
    return repair

def _online_catalog_selection_valid(brand, model):
    brand = normalize_digits(brand or "").strip()
    model = normalize_catalog_model_name(normalize_digits(model or "").strip(), brand)
    if not brand or not model:
        return False
    with public_schema_context():
        brand_item = PlatformCatalogItem.objects.filter(
            item_type="device_brand", is_active=True, name__iexact=brand
        ).first()
        if not brand_item:
            return False
        return PlatformCatalogItem.objects.filter(
            item_type="device_model",
            is_active=True,
            parent_name__iexact=brand_item.name,
        ).filter(Q(name__iexact=model) | Q(factory_model_name__iexact=model)).exists()

def _send_online_repair_otp(lead):
    provider = SmsProviderSetting.current()
    rendered_sms = render_configured_sms(
        "repair_estimate_verification",
        {
            "verification_code": lead.otp_code,
            "otp": lead.otp_code,
            "customer_name": lead.customer_name,
            "phone": lead.phone,
            "expires_minutes": "۵",
        },
        fallback_body=f"کد احراز استعلام هزینه تعمیر: {lead.otp_code}",
    )
    result = send_sms(
        provider,
        lead.phone,
        rendered_sms.body,
        pattern_code=rendered_sms.pattern_code,
        pattern_params=rendered_sms.pattern_params,
        refresh_balance=False,
        charge_wallet=False,
    )
    return result

def online_repair_request(request):
    workshop = WorkshopProfile.current()
    captcha_key = "online_repair_captcha"
    if request.method == "GET" or not request.session.get(captcha_key):
        request.session[captcha_key] = "".join(random.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(5))
    provinces, city_map = province_city_choices()
    errors = {}
    step = "details"
    lead = None
    form_data = request.POST if request.method == "POST" else {}

    if request.method == "POST":
        step = request.POST.get("step", "details")
        if step == "details":
            captcha_input = (request.POST.get("captcha") or "").strip().upper()
            captcha_expected = (request.session.get(captcha_key) or "").strip().upper()
            if not captcha_expected or not secrets.compare_digest(captcha_input, captcha_expected):
                errors["captcha"] = "\u06a9\u062f \u0627\u0645\u0646\u06cc\u062a\u06cc \u0635\u062d\u06cc\u062d \u0646\u06cc\u0633\u062a\u061b \u06a9\u067e\u0686\u0627\u06cc \u062a\u0627\u0632\u0647 \u0631\u0627 \u0648\u0627\u0631\u062f \u06a9\u0646\u06cc\u062f."
                request.session[captcha_key] = "".join(random.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(5))
            first_name, first_name_error = validate_plain_text(
                request.POST.get("customer_first_name"), field_label="نام", max_length=80, multiline=False
            )
            last_name, last_name_error = validate_plain_text(
                request.POST.get("customer_last_name"), field_label="نام خانوادگی", max_length=100, multiline=False
            )
            legacy_name, legacy_name_error = validate_plain_text(
                request.POST.get("customer_name"), field_label="نام مشتری", max_length=180, multiline=False
            )
            name = " ".join(part for part in [first_name, last_name] if part).strip() or legacy_name
            phone = normalize_phone(request.POST.get("phone"))
            province, province_error = validate_plain_text(
                request.POST.get("province"), field_label="استان", max_length=80, multiline=False
            )
            city, city_error = validate_plain_text(
                request.POST.get("city"), field_label="شهر", max_length=80, multiline=False
            )
            owner_address_full, address_error = validate_plain_text(
                request.POST.get("address"), field_label="نشانی", max_length=600, multiline=True
            )
            imei = only_digits(request.POST.get("imei"))
            device_brand = normalize_digits(request.POST.get("device_brand", "")).strip()
            device_model = normalize_catalog_model_name(
                normalize_digits(request.POST.get("device_model", "")).strip(), device_brand
            )
            detection_payload = load_imei_detection_token(
                request.POST.get("imei_detection_token"), expected_imei=imei
            )
            issue_ids = [int(x) for x in request.POST.getlist("issue_options") if str(x).isdigit()]
            custom_issue, custom_issue_error = validate_plain_text(
                request.POST.get("custom_issue"), field_label="شرح عیب", max_length=1200, multiline=True
            )
            note, note_error = validate_plain_text(
                request.POST.get("note"), field_label="یادداشت", max_length=1200, multiline=True
            )

            for field_name, field_error in {
                "customer_first_name": first_name_error,
                "customer_last_name": last_name_error,
                "customer_name": legacy_name_error,
                "province": province_error,
                "city": city_error,
                "address": address_error,
                "custom_issue": custom_issue_error,
                "note": note_error,
            }.items():
                if field_error:
                    errors[field_name] = field_error

            if len(first_name) < 2:
                errors["customer_first_name"] = "نام را کامل وارد کنید."
            if len(last_name) < 2:
                errors["customer_last_name"] = "نام خانوادگی را کامل وارد کنید."
            if not re.fullmatch(r"09\d{9}", phone or ""):
                errors["phone"] = "شماره موبایل باید با 09 شروع شود و 11 رقم باشد."
            if not province:
                errors["province"] = "استان را انتخاب کنید."
            if not city:
                errors["city"] = "شهر/شهرستان را انتخاب کنید."
            canonical_province, canonical_city = canonical_iran_location(province, city)
            if province and city and not (canonical_province and canonical_city):
                errors["city"] = "شهر انتخاب‌شده با استان مطابقت ندارد."
            elif canonical_province and canonical_city:
                province, city = canonical_province, canonical_city
            if not issue_ids and not custom_issue:
                errors["issue_options"] = "حداقل یک عیب را از لیست انتخاب کنید یا عیب را دستی بنویسید."

            if imei:
                validation = validate_imei(imei)
                if not validation.ok:
                    errors["imei"] = validation.message
                elif validation.mode != "manual_off":
                    if detection_payload:
                        device_brand = detection_payload["brand"]
                        device_model = normalize_catalog_model_name(
                            detection_payload["marketing_name"] or detection_payload["technical_model"],
                            device_brand,
                        )
                    elif not _online_catalog_selection_valid(device_brand, device_model):
                        errors["device_model"] = (
                            "شناسایی خودکار کامل نشد؛ برند والد و مدل همان برند را از مخزن واحد انتخاب کنید."
                        )
                elif not _online_catalog_selection_valid(device_brand, device_model):
                    errors["device_model"] = "برای IMEI صفر، برند والد و مدل همان برند را از مخزن واحد انتخاب کنید."
            elif not _online_catalog_selection_valid(device_brand, device_model):
                errors["device_model"] = "برند والد و مدل همان برند را از مخزن واحد انتخاب کنید."

            if not errors:
                request.session.pop(captcha_key, None)
                selected_options = list(
                    RepairIssueOption.objects.filter(id__in=issue_ids).values_list("title", flat=True)
                )
                issue_titles = selected_options + split_issue_titles(custom_issue)
                estimate_payload = estimate_online_repair_cost(device_brand, device_model, imei, issue_titles)
                otp_code = f"{secrets.randbelow(900000) + 100000}"
                device_marketing_name = marketing_alias_for_model(device_brand, device_model) or device_model
                canonical_model = resolve_catalog_item(
                    "device_model", device_model, parent_name=device_brand, technical_name=device_model
                ).item
                lead = OnlineRepairLead.objects.create(
                    status="otp_sent",
                    customer_name=name,
                    phone=phone,
                    province=province,
                    city=city,
                    address=owner_address_full,
                    device_brand=device_brand,
                    device_model=device_model,
                    device_marketing_name=device_marketing_name,
                    canonical_model_uuid=getattr(canonical_model, "canonical_id", None),
                    canonical_model_key=getattr(canonical_model, "canonical_key", "") or "",
                    imei=imei or "",
                    issue_option_ids=issue_ids,
                    issues_text=custom_issue,
                    delivery_method="bring_to_shop",
                    pickup_fee_policy="customer",
                    pickup_fee_amount=Decimal("0"),
                    pickup_address="",
                    pickup_address_map="",
                    pickup_address_detail="",
                    pickup_lat=None,
                    pickup_lng=None,
                    pickup_date="",
                    pickup_time="",
                    customer_user=attach_customer_user_to_lead(phone),
                    estimated_min_toman=estimate_payload.get("min", Decimal("0")),
                    estimated_max_toman=estimate_payload.get("max", Decimal("0")),
                    estimated_avg_toman=estimate_payload.get("avg", Decimal("0")),
                    estimate_source=estimate_payload.get("source", ""),
                    estimate_confidence=estimate_payload.get("confidence", ""),
                    otp_code=otp_code,
                    otp_sent_at=None,
                    secretary_followup_required=True,
                    note=note,
                )
                option_rows = list(RepairIssueOption.objects.filter(id__in=issue_ids))
                lead_links = []
                for option in option_rows:
                    issue_match = resolve_catalog_item("customer_issue", option.title).item
                    lead_links.append(OnlineRepairLeadIssue(
                        lead=lead,
                        issue_option=option,
                        title_snapshot=option.title,
                        canonical_issue_uuid=getattr(issue_match, "canonical_id", None),
                        canonical_issue_key=getattr(issue_match, "canonical_key", "") or "",
                    ))
                OnlineRepairLeadIssue.objects.bulk_create(lead_links, ignore_conflicts=True)
                try:
                    sms_result = _send_online_repair_otp(lead)
                except Exception as exc:
                    sms_result = None
                    logger.exception("Online repair OTP send failed for lead=%s", lead.pk)
                    errors["otp_code"] = "ارسال کد تایید انجام نشد؛ چند لحظه بعد ارسال مجدد را بزنید."
                else:
                    if not sms_result.success:
                        errors["otp_code"] = sms_result.error or "ارسال کد تایید ناموفق بود؛ ارسال مجدد را بزنید."
                    else:
                        lead.otp_sent_at = timezone.now()
                        lead.save(update_fields=["otp_sent_at", "updated_at"])
                        messages.success(request, "کد تأیید پس از بررسی کپچا ارسال شد و ۵ دقیقه اعتبار دارد.")
                step = "verify"
            else:
                step = "details"

        elif step == "verify":
            lead = get_object_or_404(OnlineRepairLead, public_id=request.POST.get("lead_id"))
            if request.POST.get("action") == "resend":
                if lead.otp_sent_at and lead.otp_sent_at > timezone.now() - timedelta(seconds=300):
                    errors["otp_code"] = "ارسال مجدد کد پس از پایان اعتبار ۵ دقیقه‌ای امکان‌پذیر است."
                else:
                    lead.otp_code = f"{secrets.randbelow(900000) + 100000}"
                    lead.otp_sent_at = None
                    lead.verification_attempts = 0
                    lead.save(update_fields=["otp_code", "otp_sent_at", "verification_attempts", "updated_at"])
                    try:
                        sms_result = _send_online_repair_otp(lead)
                    except Exception:
                        logger.exception("Online repair OTP resend failed for lead=%s", lead.pk)
                        sms_result = None
                    if sms_result and sms_result.success:
                        lead.otp_sent_at = timezone.now()
                        lead.save(update_fields=["otp_sent_at", "updated_at"])
                        messages.success(request, "کد تأیید جدید ارسال شد و ۵ دقیقه اعتبار دارد.")
                    else:
                        errors["otp_code"] = getattr(sms_result, "error", "") or "ارسال مجدد پیامک انجام نشد؛ تنظیمات سرویس پیامک را بررسی کنید."
                step = "verify"
            else:
                otp_code = only_digits(request.POST.get("otp_code"))
                lead.verification_attempts += 1
                expired = not lead.otp_sent_at or lead.otp_sent_at < timezone.now() - timedelta(seconds=300)
                if expired:
                    lead.secretary_followup_required = True
                    lead.save(update_fields=["verification_attempts", "secretary_followup_required", "updated_at"])
                    errors["otp_code"] = "اعتبار کد پایان یافته است؛ کد جدید درخواست کنید."
                    step = "verify"
                elif lead.verification_attempts > 6:
                    lead.secretary_followup_required = True
                    lead.save(update_fields=["verification_attempts", "secretary_followup_required", "updated_at"])
                    errors["otp_code"] = "تعداد تلاش بیش از حد مجاز است؛ پس از دریافت کد جدید دوباره امتحان کنید."
                    step = "verify"
                elif not secrets.compare_digest(otp_code or "", lead.otp_code or ""):
                    lead.secretary_followup_required = True
                    lead.save(update_fields=["verification_attempts", "secretary_followup_required", "updated_at"])
                    errors["otp_code"] = "کد تایید صحیح نیست."
                    step = "verify"
                else:
                    lead.otp_verified_at = timezone.now()
                    lead.secretary_followup_required = False
                    lead.save(update_fields=["otp_verified_at", "secretary_followup_required", "verification_attempts", "updated_at"])
                    publish_online_lead_for_workshops(lead)
                    request.session.pop(captcha_key, None)
                    request.session["online_repair_signup_lead"] = str(lead.public_id)
                    request.session[f"online_tracking_{lead.pk}"] = timezone.now().timestamp()
                    messages.success(request, "درخواست شما ثبت و برای تعمیرگاه‌های فعال ارسال شد.")
                    return redirect("online_repair_tracking", tracking_code=lead.tracking_code)

    public_proof = _public_repair_request_proof()
    return render(request, "public_repair_request.html", {
        "step": step,
        "errors": errors,
        "lead": lead,
        "form_data": form_data,
        "selected_issue_ids": [str(x) for x in request.POST.getlist("issue_options")] if request.method == "POST" else [],
        "issue_categories": issue_catalog_context(),
        "provinces": provinces,
        "city_map_json": json.dumps(city_map, ensure_ascii=False),
        "workshop": workshop,
        "captcha_code": request.session.get(captcha_key, ""),
        "public_price_examples": _public_repair_price_examples(),
        "public_request_count": public_proof["request_count"],
        "public_featured_workshops": public_proof["workshops"],
    })

@require_http_methods(["GET", "POST"])
def online_repair_tracking(request, tracking_code=""):
    code = _normalize_online_tracking_code(
        tracking_code or request.POST.get("tracking_code") or request.GET.get("tracking_code") or ""
    )
    lead = None
    authorized = False
    error = ""
    offers = []
    issue_rows = []
    connection_row = None
    selected_workshop = None
    selected_workshop_phone = ""
    selected_workshop_address = ""
    selection_success = False
    contact_started = False
    repair_marked = False
    sort = (request.GET.get("sort") or "price").strip()
    with _online_marketplace_schema_context():
        if code:
            lead = OnlineRepairLead.all_objects.filter(tracking_code=code).first()
            if not lead:
                error = "کد پیگیری پیدا نشد. کد را بدون متن اضافه وارد کنید یا لینک کامل پیگیری را باز کنید."
            else:
                session_key = f"online_tracking_{lead.pk}"
                granted_at = request.session.get(session_key)
                try:
                    authorized = bool(granted_at and timezone.now().timestamp() - float(granted_at) <= 1800)
                except (TypeError, ValueError):
                    request.session.pop(session_key, None)
                if not authorized and request.method == "POST":
                    phone = normalize_phone(request.POST.get("phone"))
                    if phone and secrets.compare_digest(phone, lead.phone):
                        request.session[session_key] = timezone.now().timestamp()
                        authorized = True
                    else:
                        error = "شماره موبایل با درخواست ثبت‌شده مطابقت ندارد."
                if authorized and request.method == "POST":
                    action = (request.POST.get("action") or "").strip()
                    if action in {"select_offer", "start_contact", "mark_repaired"}:
                        with transaction.atomic():
                            locked_lead = OnlineRepairLead.all_objects.select_for_update().filter(pk=lead.pk).first()
                            if not locked_lead:
                                error = "درخواست پیدا نشد؛ صفحه را تازه‌سازی کنید."
                            elif action == "mark_repaired":
                                if locked_lead.status == "customer_repaired":
                                    repair_marked = True
                                elif locked_lead.status in {"draft", "otp_sent"}:
                                    error = "این درخواست هنوز برای تعمیرگاه‌ها منتشر نشده است."
                                else:
                                    now = timezone.now()
                                    locked_lead.status = "customer_repaired"
                                    locked_lead.customer_repaired_at = now
                                    locked_lead.save(update_fields=["status", "customer_repaired_at", "updated_at"])
                                    OnlineRepairOffer.objects.filter(
                                        lead=locked_lead, status__in=["submitted", "seen"]
                                    ).update(status="expired", updated_at=now)
                                    OnlineRepairConnection.all_objects.filter(
                                        lead=locked_lead, status="active"
                                    ).update(status="closed", updated_at=now)
                                    lead = locked_lead
                                    repair_marked = True
                            elif not locked_lead.is_offer_window_open:
                                now = timezone.now()
                                OnlineRepairOffer.objects.filter(
                                    lead=locked_lead, status__in=["submitted", "seen"]
                                ).update(status="expired", updated_at=now)
                                if locked_lead.status != "matched":
                                    locked_lead.status = "expired"
                                    locked_lead.save(update_fields=["status", "updated_at"])
                                    lead = locked_lead
                                error = "مهلت سه‌روزهٔ قیمت‌دهی و انتخاب پایان یافته است. ارتباط فعال قبلی همچنان در دسترس می‌ماند."
                            elif action == "select_offer":
                                try:
                                    offer_id = int(request.POST.get("offer_id") or 0)
                                except (TypeError, ValueError):
                                    offer_id = 0
                                offer = OnlineRepairOffer.objects.select_for_update().filter(
                                    pk=offer_id, lead=locked_lead, status__in=["submitted", "seen", "accepted"]
                                ).first()
                                if not offer:
                                    error = "این پیشنهاد دیگر قابل انتخاب نیست؛ صفحه را تازه‌سازی کنید."
                                elif locked_lead.selected_offer_id == offer.pk:
                                    selection_success = True
                                elif locked_lead.selected_offer_at and timezone.now() < locked_lead.selected_offer_at + timedelta(hours=6):
                                    error = locked_lead.selection_remaining_display + "."
                                else:
                                    now = timezone.now()
                                    locked_lead.selected_offer = offer
                                    locked_lead.selected_offer_at = now
                                    locked_lead.save(update_fields=["selected_offer", "selected_offer_at", "updated_at"])
                                    lead = locked_lead
                                    selection_success = True
                            elif action == "start_contact":
                                selected_offer = OnlineRepairOffer.objects.select_for_update().filter(
                                    pk=locked_lead.selected_offer_id,
                                    lead=locked_lead,
                                    status__in=["submitted", "seen", "accepted"],
                                ).first()
                                if not selected_offer:
                                    error = "ابتدا یک پیشنهاد را انتخاب کنید. انتخاب، شمارهٔ شما را نمایش نمی‌دهد؛ شروع ارتباط جداگانه است."
                                else:
                                    active = OnlineRepairConnection.all_objects.select_for_update().filter(
                                        lead=locked_lead, status="active"
                                    ).first()
                                    if active and active.offer_id == selected_offer.pk:
                                        contact_started = True
                                    else:
                                        now = timezone.now()
                                        if active:
                                            active.status = "closed"
                                            active.save(update_fields=["status", "updated_at"])
                                        OnlineRepairConnection.all_objects.create(
                                            organization_id=locked_lead.organization_id,
                                            lead=locked_lead,
                                            offer=selected_offer,
                                            workshop=selected_offer.workshop,
                                            customer_user=locked_lead.customer_user,
                                            customer_name=locked_lead.customer_name,
                                            customer_phone=locked_lead.phone,
                                            status="active",
                                            established_at=now,
                                        )
                                        selected_offer.status = "accepted"
                                        selected_offer.accepted_at = selected_offer.accepted_at or now
                                        selected_offer.contact_shared_at = selected_offer.contact_shared_at or now
                                        selected_offer.save(update_fields=["status", "accepted_at", "contact_shared_at", "updated_at"])
                                        if locked_lead.status != "matched":
                                            locked_lead.status = "matched"
                                            locked_lead.save(update_fields=["status", "updated_at"])
                                        lead = locked_lead
                                        contact_started = True
                if authorized:
                    issue_rows = list(lead.lead_issues.order_by("id"))
                    order_map = {"price":("final_price_toman","created_at"),"near":("distance_km","final_price_toman"),"rating":("-workshop_rating","final_price_toman"),"warranty":("-warranty_days","final_price_toman")}
                    offers = list(OnlineRepairOffer.objects.filter(lead=lead).select_related("workshop").order_by(*order_map.get(sort,order_map["price"]),"id"))
                    connection_row=OnlineRepairConnection.all_objects.filter(lead=lead,status="active").select_related("workshop","offer").order_by("-established_at").first()
                    selected_workshop_phone = ""
                    selected_workshop_address = ""
                    if connection_row:
                        selected_workshop=connection_row.workshop
                        selected_workshop_phone = selected_workshop.phone or ""
                        selected_workshop_address = selected_workshop.address or ""
                        if not selected_workshop_phone or not selected_workshop_address:
                            schema = operational_schema_for_organization(selected_workshop) or selected_workshop.schema_name
                            if schema:
                                with tenant_schema_context(schema):
                                    profile = WorkshopProfile.objects.order_by("id").first()
                                    if profile:
                                        selected_workshop_phone = selected_workshop_phone or profile.support_phone or profile.phone or profile.mobile
                                        selected_workshop_address = selected_workshop_address or profile.address_from_map or profile.address or profile.address_detail
    return render(request, "public_repair_tracking.html", {
        "tracking_code": code,
        "lead": lead if authorized else None,
        "authorized": authorized,
        "offers": offers,
        "issue_rows": issue_rows,
        "sort": sort,
        "error": error,
        "connection": connection_row,
        "selected_workshop": selected_workshop,
        "selected_workshop_phone": selected_workshop_phone,
        "selected_workshop_address": selected_workshop_address,
        "selected_offer_id": lead.selected_offer_id if authorized and lead else None,
        "selected_offer": next((offer for offer in offers if authorized and lead and offer.pk == lead.selected_offer_id), None),
        "offer_window_open": lead.is_offer_window_open if authorized and lead else False,
        "selection_can_change": lead.can_change_offer_selection if authorized and lead else False,
        "selection_remaining_display": lead.selection_remaining_display if authorized and lead else "",
        "contact_start_allowed": bool(authorized and lead and lead.is_offer_window_open and lead.selected_offer_id and (not connection_row or connection_row.offer_id != lead.selected_offer_id)),
        "contact_started": contact_started,
        "repair_marked": repair_marked,
        "selection_success": selection_success,
        "offers_count": len(offers),
        "issue_titles": [getattr(row, "title_snapshot", "") for row in issue_rows if getattr(row, "title_snapshot", "")],
    })

def online_request_dispatch_courier(request, request_id):
    customer_request = get_object_or_404(
        CustomerRepairRequest.objects.select_related("repair", "repair__device", "repair__device__customer"),
        pk=request_id,
    )
    return _dispatch_courier_for_request(request, customer_request, redirect_to="repairs:online_requests", delivery_mode=False)

def online_request_start_repair(request, request_id):
    customer_request = get_object_or_404(
        CustomerRepairRequest.objects.select_related("repair", "repair__device", "repair__device__customer"),
        pk=request_id,
    )
    repair = customer_request.repair
    if request.method == "POST":
        if repair.status not in {"done", "delivered", "returned"}:
            repair.status = "repairing"
            repair.repair_result = "pending"
            repair.save(update_fields=["status", "repair_result"])
            ensure_repair_issue_costs(repair)
            messages.success(request, f"قبض {repair.code} به لیست درحال اقدام منتقل شد.")
        else:
            messages.warning(request, "این پذیرش در وضعیت فعلی قابل انتقال به درحال اقدام نیست.")
    return redirect("repairs:online_requests")

def _public_repair_route_from_data(code, route_data):
    """Resolve a signed/cached public repair route with one public query."""
    if not isinstance(route_data, dict):
        return None
    normalized_code = normalize_digits(code).strip()
    if normalize_digits(route_data.get("code", "")).strip() != normalized_code:
        return None
    try:
        repair_id = int(route_data.get("repair_id"))
        organization_id = int(route_data.get("organization_id"))
    except (TypeError, ValueError):
        return None
    schema_name = str(route_data.get("schema_name") or "").strip()
    if not schema_name:
        return None
    from django_tenants.utils import schema_context
    with schema_context("public"):
        organization = Organization.objects.filter(
            pk=organization_id,
            schema_name=schema_name,
            status__in=["trial", "active", "suspended"],
        ).only("id", "name", "schema_name", "is_default").first()
    if not organization:
        return None
    return {"schema_name": schema_name, "organization": organization, "repair_id": repair_id}


def _resolve_short_repair_tenant(code, route_token=""):
    """Resolve one public repair route without assuming schema == organization.

    Some installations use a controlled shared schema for several organizations,
    while older rows can still live in dedicated schemas.  The repair row's
    organization_id is therefore the logical tenant and the schema where the row
    was found is only the storage location.
    """
    normalized_code = normalize_digits(code).strip()
    if not normalized_code:
        return None
    if not getattr(settings, "ENABLE_DJANGO_TENANTS", False) or connection.vendor != "postgresql":
        return {"schema_name": connection.schema_name if hasattr(connection, "schema_name") else "public", "organization": getattr(connection, "tenant", None), "repair_id": None}
    try:
        from django_tenants.utils import schema_context
    except ImportError:  # pragma: no cover
        return {"schema_name": "public", "organization": None, "repair_id": None}

    # A signed route is included in all newly issued receipt links.  It turns
    # route resolution into a single public-schema lookup rather than a scan
    # across every tenant schema.
    if route_token:
        try:
            signed_route = signing.loads(route_token, salt="iranfixit-public-repair-route-v1")
        except signing.BadSignature:
            signed_route = None
        route = _public_repair_route_from_data(normalized_code, signed_route)
        if route:
            return route

    cache_key = "iranfixit:public-repair-route:" + hashlib.sha256(normalized_code.encode("utf-8")).hexdigest()
    try:
        cached_route = cache.get(cache_key)
    except Exception:
        cached_route = None
    route = _public_repair_route_from_data(normalized_code, cached_route)
    if route:
        return route

    with schema_context("public"):
        organizations = list(
            Organization.objects.filter(status__in=["trial", "active", "suspended"])
            .exclude(schema_name="")
            .only("id", "name", "schema_name", "is_default")
        )
        organization_by_id = {organization.id: organization for organization in organizations}

    schema_owners = {}
    for organization in organizations:
        schema_owners.setdefault(organization.schema_name, organization)

    matches = []
    seen = set()
    for schema_name, schema_owner in schema_owners.items():
        try:
            with schema_context(schema_name):
                rows = list(
                    Repair.all_objects.filter(code=normalized_code)
                    .values("id", "organization_id")[:25]
                )
            for row in rows:
                logical_org = organization_by_id.get(row.get("organization_id")) or schema_owner
                key = (schema_name, row["id"], getattr(logical_org, "id", None))
                if key in seen:
                    continue
                seen.add(key)
                matches.append({
                    "schema_name": schema_name,
                    "organization": logical_org,
                    "repair_id": row["id"],
                })
                if len(matches) > 20:
                    break
        except Exception:
            continue
        if len(matches) > 20:
            break
    if len(matches) == 1:
        route = matches[0]
        try:
            cache.set(
                cache_key,
                {
                    "code": normalized_code,
                    "repair_id": route["repair_id"],
                    "organization_id": route["organization"].id,
                    "schema_name": route["schema_name"],
                },
                timeout=60 * 60 * 24,
            )
        except Exception:
            pass
        return route
    return matches

def _repair_route_token(request, repair):
    organization = getattr(request, "organization", None)
    schema_name = getattr(connection, "schema_name", "") or getattr(organization, "schema_name", "")
    return signing.dumps(
        {
            "organization_id": getattr(organization, "id", None) or repair.organization_id,
            "schema_name": schema_name,
            "repair_id": repair.id,
            "repair_code": repair.code,
        },
        salt="iranfixit-public-payment-route-v1",
        compress=True,
    )

def _align_public_repair_relationships(repair, organization):
    """Repair legacy organization drift inside the currently selected schema."""
    organization_id = getattr(organization, "id", None)
    if not organization_id:
        return repair
    customer_id = getattr(repair.device, "customer_id", None)
    if customer_id:
        Customer.all_objects.filter(pk=customer_id).exclude(organization_id=organization_id).update(organization_id=organization_id)
    if repair.device_id:
        Device.all_objects.filter(pk=repair.device_id).exclude(organization_id=organization_id).update(organization_id=organization_id)
        repair.device.organization_id = organization_id
        if getattr(repair.device, "customer", None):
            repair.device.customer.organization_id = organization_id
    Repair.all_objects.filter(pk=repair.id).exclude(organization_id=organization_id).update(organization_id=organization_id)
    repair.organization_id = organization_id
    Invoice.all_objects.filter(repair_id=repair.id).exclude(organization_id=organization_id).update(organization_id=organization_id)
    CustomerRepairRequest.all_objects.filter(repair_id=repair.id).exclude(organization_id=organization_id).update(organization_id=organization_id)
    RepairIssueCost.all_objects.filter(repair_id=repair.id).exclude(organization_id=organization_id).update(organization_id=organization_id)
    RepairNotification.all_objects.filter(repair_id=repair.id).exclude(organization_id=organization_id).update(organization_id=organization_id)
    RepairFeedback.all_objects.filter(repair_id=repair.id).exclude(organization_id=organization_id).update(organization_id=organization_id)
    # Financial ledger ownership is deliberately NOT repaired from a public
    # request. Changing organization_id with QuerySet.update() would bypass
    # balance/summarization hooks and could create cross-tenant ledger links.
    # financial_integrity_audit reports these legacy rows for operator repair.
    return repair

def _repair_tracking_session_key(repair):
    return f"repair_tracking_verified:{repair.organization_id or 'none'}:{repair.id}"

def _repair_tracking_otp_session_key(repair):
    return f"repair_tracking_otp:{repair.organization_id or 'none'}:{repair.id}"

def _repair_tracking_phone_candidates(repair):
    customer = getattr(getattr(repair, "device", None), "customer", None)
    values = {
        normalize_phone(getattr(customer, "phone", "")),
        normalize_phone(getattr(customer, "second_phone", "")),
    }
    return {value for value in values if re.fullmatch(r"09\d{9}", value or "")}

def _repair_tracking_access_granted(request, repair):
    data = request.session.get(_repair_tracking_session_key(repair)) or {}
    if not (
        str(data.get("repair_id") or "") == str(repair.id)
        and str(data.get("organization_id") or "") == str(repair.organization_id or "")
    ):
        return False
    try:
        verified_at = datetime.fromisoformat(str(data.get("verified_at") or ""))
        if timezone.is_naive(verified_at):
            verified_at = timezone.make_aware(verified_at, timezone.get_current_timezone())
    except (TypeError, ValueError):
        return False
    return timezone.now() - verified_at <= timedelta(minutes=30)

def _repair_tracking_gate(request, repair, code, *, details=False):
    phone = normalize_phone(request.POST.get("phone") or "")
    otp_code = only_digits(request.POST.get("otp_code"))
    action = request.POST.get("tracking_action") or "send_otp"
    errors = {}
    otp_sent = False
    otp_retry_after = 0
    verified = False

    if request.method == "POST":
        if not re.fullmatch(r"09\d{9}", phone or ""):
            errors["phone"] = "شماره موبایل معتبر وارد کنید."
        elif phone not in _repair_tracking_phone_candidates(repair):
            otp_sent = True
        elif action == "verify_otp":
            session_data = request.session.get(_repair_tracking_otp_session_key(repair)) or {}
            token = session_data.get("token") if session_data.get("phone") == phone else ""
            result = verify_otp(token, phone, "repair_tracking", otp_code)
            if result.success:
                challenge = verified_challenge(result.token, phone, "repair_tracking")
                if challenge:
                    consume_challenge(challenge)
                request.session[_repair_tracking_session_key(repair)] = {
                    "repair_id": repair.id,
                    "organization_id": repair.organization_id or "",
                    "verified_at": timezone.now().isoformat(),
                }
                request.session.modified = True
                verified = True
            else:
                errors["otp_code"] = result.error or "کد تایید صحیح نیست."
        else:
            result = create_and_send_otp(
                request,
                phone,
                "repair_tracking",
                context_extra={
                    "repair_code": normalize_digits(code),
                    "repair_id": repair.id,
                    "organization_id": repair.organization_id or "",
                },
            )
            if result.success:
                request.session[_repair_tracking_otp_session_key(repair)] = {
                    "token": result.token,
                    "phone": phone,
                    "repair_id": repair.id,
                    "organization_id": repair.organization_id or "",
                }
                request.session.modified = True
                otp_sent = True
            else:
                errors["general"] = result.error or "ارسال کد تایید انجام نشد."
                otp_retry_after = result.retry_after or 0

    if verified:
        target = "short_repair_details" if details else "short_repair_status"
        return redirect(target, code=normalize_digits(code))

    return render(
        request,
        "repairs/customer_tracking_verify.html",
        {
            "receipt_code": normalize_digits(code),
            "phone": phone,
            "otp_sent": otp_sent,
            "otp_retry_after": otp_retry_after,
            "errors": errors,
            "details": details,
        },
    )

def _render_short_tracking_in_schema(request, code, *, details=False, repair_id=None):
    normalized_code = normalize_digits(code).strip()
    repair_qs = Repair.all_objects.select_related("device", "device__customer")
    if repair_id:
        repair_qs = repair_qs.filter(pk=repair_id)
    else:
        repair_qs = repair_qs.filter(code=normalized_code)
    repair = repair_qs.first()
    if not repair:
        return render(
            request,
            "repairs/customer_tracking_not_found.html",
            {"receipt_code": normalized_code},
            status=404,
        )
    if details:
        return _customer_review_current_schema(request, normalized_code, repair_id=repair.id)
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    outsource_job = _tracking_outsource_job(repair)
    outsource_workflow_pending = bool(outsource_job and outsource_job.status in {"sent", "working", "ready"})
    # Never expose the destination workshop's financial details on a public
    # tracking page. For a normal repair, keep the invoice fields needed to
    # calculate the actual remaining amount (after deposit, payments, etc.).
    invoice = None if outsource_job else Invoice.all_objects.filter(repair=repair).first()
    show_successful_repair = bool(
        not outsource_job
        and repair.repair_result == "success"
        and repair.status in {"done", "delivered"}
    )
    invoice_payable = invoice_amounts(invoice, repair)["payable"] if show_successful_repair and invoice else None
    device_model_image = ""
    device_model_label = " ".join(filter(None, [
        getattr(repair.device, "brand", ""),
        getattr(repair.device, "marketing_name", "") or getattr(repair.device, "model", ""),
    ])).strip()
    if getattr(repair.device, "canonical_model_uuid", None):
        try:
            with public_schema_context():
                catalog_model = PlatformCatalogItem.objects.filter(
                    canonical_id=repair.device.canonical_model_uuid,
                    item_type="device_model",
                    is_active=True,
                ).only("image_file", "image_url").first()
            device_model_image = catalog_model.image_src if catalog_model else ""
        except Exception:
            logger.exception("Could not load public catalog image for tracking summary", extra={"repair_id": repair.id})
    workshop = (
        WorkshopProfile.all_objects.filter(organization_id=repair.organization_id).first()
        if repair.organization_id
        else WorkshopProfile.all_objects.filter(pk=1).first()
    )
    return render(
        request,
        "repairs/customer_tracking_summary.html",
        {
            "repair": repair,
            "invoice": invoice,
            "show_successful_repair": show_successful_repair,
            "invoice_payable": invoice_payable,
            "device_model_image": device_model_image,
            "device_model_label": device_model_label,
            "tracking_status_label": "در حال تعمیر" if outsource_workflow_pending else public_tracking_status_label(repair),
            "outsource_workflow_pending": outsource_workflow_pending,
            "details_url": (
                f"{reverse('short_repair_details', kwargs={'code': normalized_code})}?"
                f"{urlencode({'route': request.GET.get('route', '')})}"
                if request.GET.get("route")
                else reverse("short_repair_details", kwargs={"code": normalized_code})
            ),
            "workshop": workshop,
        },
    )

def _dispatch_short_tracking(request, code, *, details=False):
    normalized_code = normalize_digits(code).strip()
    if not normalized_code:
        return render(request, "repairs/customer_tracking_not_found.html", {"receipt_code": ""}, status=404)
    route = _resolve_short_repair_tenant(normalized_code, request.GET.get("route", ""))
    if route is None or isinstance(route, list):
        contacts = []
        for item in (route or []):
            organization = item.get("organization") if isinstance(item, dict) else item
            schema_name = item.get("schema_name") if isinstance(item, dict) else getattr(organization, "schema_name", "")
            phone = ""
            try:
                from django_tenants.utils import schema_context
                with schema_context(schema_name):
                    profile = WorkshopProfile.all_objects.filter(organization_id=getattr(organization, "id", None)).first() or WorkshopProfile.all_objects.first()
                    phone = getattr(profile, "phone", "") or getattr(profile, "mobile", "") or ""
            except Exception:
                pass
            contacts.append({"name": getattr(organization, "name", "تعمیرگاه"), "phone": phone})
        return render(request, "repairs/customer_tracking_not_found.html", {"receipt_code": normalized_code, "workshop_contacts": contacts}, status=404)

    organization = route.get("organization")
    schema_name = route.get("schema_name")
    repair_id = route.get("repair_id")
    if not getattr(settings, "ENABLE_DJANGO_TENANTS", False) or connection.vendor != "postgresql":
        previous_organization = getattr(request, "organization", None)
        request.organization = organization or previous_organization
        try:
            return _render_short_tracking_in_schema(request, normalized_code, details=details, repair_id=repair_id)
        finally:
            request.organization = previous_organization

    from django_tenants.utils import schema_context
    context_token = set_current_organization_id(getattr(organization, "id", None))
    previous_organization = getattr(request, "organization", None)
    try:
        with schema_context(schema_name):
            request.organization = organization
            return _render_short_tracking_in_schema(request, normalized_code, details=details, repair_id=repair_id)
    finally:
        request.organization = previous_organization
        reset_current_organization_id(context_token)

def customer_review(request, code):
    """Minimal public tracking page: receipt number, status, and details CTA only."""
    if request.method not in {"GET", "POST"}:
        return HttpResponseNotAllowed(["GET", "POST"])
    return _dispatch_short_tracking(request, code, details=False)

def customer_review_details(request, code):
    """Full public acceptance details, opened explicitly from the short page."""
    return _dispatch_short_tracking(request, code, details=True)

def _customer_review_current_schema(request, code, repair_id=None):
    # The tenant schema is already selected by _dispatch_short_tracking. Use
    # all_objects here because legacy rows may have a missing/stale
    # organization_id even though they belong to this PostgreSQL schema. The
    # previous scoped lookup made /r/<code> work while /details/ returned 404.
    repair_qs = Repair.all_objects.select_related("device", "device__customer")
    repair = get_object_or_404(
        repair_qs,
        pk=repair_id,
    ) if repair_id else get_object_or_404(repair_qs, code=normalize_digits(code))
    if request.method == "POST":
        _align_public_repair_relationships(repair, getattr(request, "organization", None))
    outsource_job = _tracking_outsource_job(repair)
    is_outsourced_repair = bool(outsource_job)
    outsource_workflow_pending = bool(outsource_job and outsource_job.status in {"sent", "working", "ready"})
    invoice = Invoice.all_objects.filter(repair=repair).first()
    customer_request = CustomerRepairRequest.all_objects.filter(repair=repair).first()
    if customer_request is None:
        # Avoid writing to the database on a public GET. The object is persisted
        # only if the customer submits an action.
        customer_request = CustomerRepairRequest(repair=repair, organization_id=getattr(request.organization, "id", None) or repair.organization_id)
    workshop = WorkshopProfile.all_objects.filter(organization_id=getattr(request.organization, "id", None)).first() or WorkshopProfile.all_objects.filter(pk=1).first() or WorkshopProfile()
    courier_mission = None
    try:
        with public_schema_context():
            courier_mission = CourierDeliveryMission.objects.select_related("assigned_courier").filter(
                workshop_id=repair.organization_id, repair_id=repair.id
            ).first()
    except Exception:
        logger.exception("Could not load public courier mission", extra={"repair_id": repair.id})
    customer_actions_allowed = (
        not outsource_workflow_pending
        and repair.status == "done"
        and repair.repair_result == "success"
        and invoice is not None
        and invoice.total_cost > 0
    )
    errors = {}
    invoice_payable = invoice_amounts(invoice, repair)["payable"] if invoice else Decimal("0")
    device_model_image = ""
    if getattr(repair.device, "canonical_model_uuid", None):
        try:
            with public_schema_context():
                catalog_model = PlatformCatalogItem.objects.filter(
                    canonical_id=repair.device.canonical_model_uuid,
                    item_type="device_model",
                    is_active=True,
                ).only("image_file", "image_url").first()
            device_model_image = catalog_model.image_src if catalog_model else ""
        except Exception:
            logger.exception("Could not load public catalog image for repair tracking", extra={"repair_id": repair.id})
    amount_sms_codes = (
        "repair_success_customer_with_amount",
        "repair_success_colleague_with_amount",
        "repair_status_changed_with_amount",
        "delivery_customer_with_amount",
        "delivery_colleague_with_amount",
    )
    result_sms_with_price = bool(
        not is_outsourced_repair
        and invoice
        and RepairNotification.objects.filter(
            repair=repair,
            channel="sms",
            template_code__in=amount_sms_codes,
        ).exists()
    )
    # Public tracking must stay read-only; gateway rows are provisioned from
    # the superadmin settings flow, not by an anonymous GET request.
    active_gateways = [
        gateway
        for gateway in PaymentGatewaySetting.all_objects.filter(
            organization_id=repair.organization_id,
            is_active=True,
        ).order_by("-is_default", "gateway")
        if gateway.is_configured
    ]
    default_gateway = next((gateway for gateway in active_gateways if gateway.is_default), active_gateways[0] if active_gateways else None)
    pickup_fee_default = safe_money(workshop.courier_fee)
    default_pickup_fee_policy = workshop_courier_policy(workshop)
    pickup_fee_customer_can_choose = bool(getattr(workshop, "courier_fee_customer_can_choose", False))
    feedback = RepairFeedback.objects.filter(repair=repair).first()
    feedback_deadline = (repair.delivered_at + timedelta(days=3)) if repair.delivered_at else None
    customer_feedback_open = bool(
        repair.status == "delivered"
        and feedback_deadline
        and timezone.now() <= feedback_deadline
        and not getattr(feedback, "customer_submitted_at", None)
    )
    experience_issue_choices = list(dict.fromkeys(
        (str(issue_uuid), title)
        for issue_uuid, title in repair.issue_costs.exclude(canonical_issue_uuid__isnull=True)
        .order_by("id").values_list("canonical_issue_uuid", "title")[:12]
        if issue_uuid
    ))
    customer_experience_form = None

    if request.method == "POST":
        action = request.POST.get("action", "save_request")
        if action == "customer_rating":
            feedback = RepairFeedback.objects.filter(repair=repair).first()
            feedback_deadline = (repair.delivered_at + timedelta(days=3)) if repair.delivered_at else None
            if repair.status != "delivered":
                errors["general"] = "ثبت امتیاز بعد از تحویل نهایی دستگاه فعال می‌شود."
            elif feedback and feedback.customer_submitted_at:
                errors["general"] = "امتیاز شما قبلاً ثبت شده و فقط یک‌بار قابل ارسال است."
            elif not feedback_deadline or timezone.now() > feedback_deadline:
                errors["general"] = "مهلت سه‌روزه امتیازدهی این پرونده پایان یافته است."
            else:
                score = int(only_digits(request.POST.get("customer_score")) or 0)
                if score < 1 or score > 5:
                    errors["general"] = "امتیاز باید بین ۱ تا ۵ باشد."
                else:
                    public_opinion = request.POST.get("public_opinion_consent") == "on"
                    opinion_form = None
                    if public_opinion:
                        from blog.forms import CustomerExperienceOpinionForm
                        opinion_form = CustomerExperienceOpinionForm(request.POST, issue_choices=experience_issue_choices)
                        if not experience_issue_choices or not opinion_form.is_valid():
                            errors["public_opinion"] = (
                                "برای انتشار نظر، عیب همین پذیرش را انتخاب و متن را بررسی کنید."
                                if experience_issue_choices else
                                "برای این دستگاه عیب متصل به مخزن ثبت نشده است؛ نظر عمومی قابل اتصال نیست."
                            )
                    if not errors:
                        try:
                            with transaction.atomic():
                                if public_opinion:
                                    from blog.services import record_customer_experience_opinion
                                    record_customer_experience_opinion(
                                        repair=repair,
                                        organization=getattr(request, "organization", None),
                                        schema_name=getattr(connection, "schema_name", "public"),
                                        issue_uuid=opinion_form.cleaned_data["issue_uuid"],
                                        body=opinion_form.cleaned_data["body"],
                                    )
                                feedback, _created = RepairFeedback.objects.get_or_create(repair=repair)
                                feedback.customer_score = score
                                feedback.customer_comment = normalize_digits(request.POST.get("customer_comment", "")).strip()
                                feedback.customer_submitted_at = timezone.now()
                                feedback.save(update_fields=["customer_score", "customer_comment", "customer_submitted_at", "updated_at"])
                        except DjangoValidationError as exc:
                            errors["public_opinion"] = "; ".join(exc.messages)
                        else:
                            if public_opinion:
                                messages.success(request, "امتیاز شما ثبت شد و نظر بی‌نامتان پس از بازبینی تحریریه منتشر می‌شود.")
                            else:
                                messages.success(request, "نظر شما ثبت شد. ممنون از همراهی‌تان.")
                            return redirect("short_repair_status", code=normalize_digits(repair.code))
        if action == "save_request":
            previous_discount = customer_request.discount_code
            previous_courier = customer_request.courier_requested
            previous_payment = customer_request.payment_method
            previous_pickup_fee_status = customer_request.pickup_fee_payment_status
            previous_pickup_fee_amount = safe_money(customer_request.pickup_fee_amount)
            wants_courier = request.POST.get("courier_requested") == "on"
            terms_accepted = request.POST.get("courier_terms_accepted") == "on" or bool(customer_request.courier_terms_accepted_at)
            payment_method = request.POST.get("payment_method", customer_request.payment_method)
            if pickup_fee_customer_can_choose:
                pickup_fee_policy = request.POST.get("pickup_fee_policy", customer_request.pickup_fee_policy or default_pickup_fee_policy)
            else:
                pickup_fee_policy = default_pickup_fee_policy
            pickup_address_map = request.POST.get("pickup_address_map", "").strip()
            pickup_address_detail = request.POST.get("pickup_address_detail", "").strip()
            pickup_address_full = compact_address(pickup_address_map, pickup_address_detail)
            valid_policies = {choice[0] for choice in CustomerRepairRequest.PICKUP_FEE_POLICY}
            if pickup_fee_policy not in valid_policies:
                pickup_fee_policy = default_pickup_fee_policy
            pickup_fee_policy = default_pickup_fee_policy

            if not customer_actions_allowed and (wants_courier or payment_method in {"gateway", "on_delivery"}):
                errors["general"] = "درخواست پیک و پرداخت فقط برای تعمیر موفق و دارای مبلغ قابل پرداخت فعال است."
            if customer_request.pickup_fee_payment_status == "paid" and not wants_courier:
                errors["general"] = "درخواست پیک پرداخت‌شده از این صفحه قابل لغو نیست؛ برای لغو با تعمیرگاه هماهنگ کنید."
            if wants_courier and customer_actions_allowed:
                if not terms_accepted:
                    errors["general"] = "برای ثبت درخواست پیک باید قوانین ارسال را مطالعه و تأیید کنید."
                if not active_gateways:
                    errors["general"] = "درگاه اختصاصی تعمیرگاه برای پرداخت تعمیر و پیک فعال نیست؛ درخواست پیک تا تکمیل درگاه قابل ثبت نیست."
                if pickup_fee_policy == "customer" and pickup_fee_default <= 0:
                    errors["general"] = "کرایه پیک در تنظیمات تعمیرگاه تعریف نشده است. برای حالت پرداخت مشتری، مبلغ کرایه پایه را وارد کنید."
                if not pickup_address_map:
                    errors["pickup_address"] = "محل دریافت را از روی نقشه انتخاب کنید."
                if not request.POST.get("pickup_date", "").strip():
                    errors["pickup_date"] = "تاریخ دریافت پیک را وارد کنید."
                if not request.POST.get("pickup_time", "").strip():
                    errors["pickup_time"] = "ساعت دریافت پیک را وارد کنید."
                if not request.POST.get("pickup_lat", "").strip() or not request.POST.get("pickup_lng", "").strip():
                    errors["pickup_address"] = "محل دریافت را از روی نقشه مشخص کنید تا مختصات دقیق ذخیره شود."

            if not errors:
                customer_request.payment_method = ("gateway" if wants_courier else payment_method) if customer_actions_allowed else ""
                customer_request.discount_code = request.POST.get("discount_code", "").strip() if customer_actions_allowed else ""
                customer_request.courier_requested = wants_courier if customer_actions_allowed else False
                if customer_request.courier_requested and not customer_request.courier_terms_accepted_at:
                    customer_request.courier_terms_accepted_at = timezone.now()
                    customer_request.courier_terms_version = f"workshop:{workshop.pk}:v1"
                customer_request.pickup_date_choice = request.POST.get("pickup_date_choice", "").strip() if customer_request.courier_requested else ""
                customer_request.pickup_address = pickup_address_full if customer_request.courier_requested else ""
                customer_request.pickup_address_map = pickup_address_map if customer_request.courier_requested else ""
                customer_request.pickup_address_detail = pickup_address_detail if customer_request.courier_requested else ""
                customer_request.pickup_date = request.POST.get("pickup_date", "").strip() if customer_request.courier_requested else ""
                customer_request.pickup_time = request.POST.get("pickup_time", "").strip() if customer_request.courier_requested else ""
                customer_request.pickup_lat = normalize_money(request.POST.get("pickup_lat")) or None if customer_request.courier_requested else None
                customer_request.pickup_lng = normalize_money(request.POST.get("pickup_lng")) or None if customer_request.courier_requested else None
                customer_request.pickup_eta_minutes = int(only_digits(request.POST.get("pickup_eta_minutes")) or 0) if customer_request.courier_requested else 0
                customer_request.note = request.POST.get("note", "").strip()

                if customer_request.courier_requested:
                    amount = Decimal("0") if pickup_fee_policy == "workshop_free" else pickup_fee_default
                    customer_request.pickup_fee_amount = amount
                    customer_request.pickup_fee_policy = pickup_fee_policy
                    if amount <= 0:
                        customer_request.pickup_fee_payment_status = "not_required"
                    elif customer_request.pickup_fee_payment_status != "paid":
                        # Ready-for-delivery courier service is prepaid.  A mission is
                        # published to courier users only after the workshop gateway
                        # confirms repair + courier payment.
                        customer_request.pickup_fee_payment_status = "pending"
                        customer_request.pickup_fee_paid_at = None
                        customer_request.pickup_fee_tracking_code = ""
                        customer_request.pickup_fee_note = "در انتظار پرداخت آنلاین تعمیر و کرایه پیک از درگاه اختصاصی تعمیرگاه"
                else:
                    customer_request.pickup_fee_amount = Decimal("0")
                    customer_request.pickup_fee_policy = "customer"
                    if customer_request.pickup_fee_payment_status != "paid":
                        customer_request.pickup_fee_payment_status = "not_required"
                        customer_request.pickup_fee_paid_at = None
                        customer_request.pickup_fee_tracking_code = ""
                        customer_request.pickup_fee_note = ""
                old_postpaid_amount = previous_pickup_fee_amount if previous_pickup_fee_status == "postpaid" else Decimal("0")
                new_postpaid_amount = (
                    safe_money(customer_request.pickup_fee_amount)
                    if customer_request.pickup_fee_payment_status == "postpaid" else Decimal("0")
                )
                if invoice and old_postpaid_amount != new_postpaid_amount:
                    invoice.total_cost = max_zero(safe_money(invoice.total_cost) - old_postpaid_amount + new_postpaid_amount)
                    invoice.is_paid = False
                    invoice.paid_at = None
                    invoice.save(update_fields=["total_cost", "is_paid", "paid_at"])
                customer_request.save()
                if (
                    customer_request.courier_requested
                    and customer_request.pickup_fee_policy == "workshop_free"
                    and invoice
                    and max_zero(safe_money(invoice.total_cost) - safe_money(invoice.discount_amount) - safe_money(invoice.deposit_amount)) <= 0
                ):
                    # A free-to-customer courier request needs no new payment callback.
                    # Publish immediately when the repair invoice is already settled.
                    from billing.payment_views import _publish_courier_mission_if_ready
                    _publish_courier_mission_if_ready(repair, invoice, customer_request, "WORKSHOP-FREE")

                if customer_request.payment_method == "on_delivery" and previous_payment != "on_delivery":
                    log_internal_notification_once(
                        repair,
                        "pay_on_delivery",
                        f"مشتری برای قبض {repair.code} پرداخت در محل را انتخاب کرد.",
                        customer_review_url(request, repair),
                    )
                if customer_request.discount_code and customer_request.discount_code != previous_discount:
                    log_internal_notification_once(
                        repair,
                        "discount_used",
                        f"مشتری برای قبض {repair.code} از کد تخفیف {customer_request.discount_code} استفاده کرد.",
                        customer_review_url(request, repair),
                    )
                if customer_request.courier_requested and not previous_courier:
                    message = (
                        f"درخواست ارسال با پیک برای قبض {repair.code} ثبت شد. "
                        f"محل دریافت: {customer_request.pickup_address} | "
                        f"زمان: {customer_request.pickup_date} ساعت {customer_request.pickup_time} | "
                        f"زمان تقریبی مسیر: {customer_request.pickup_eta_minutes or 30} دقیقه | "
                        f"کرایه پیک: {int(customer_request.pickup_fee_amount):,} تومان"
                    )
                    log_internal_notification_once(repair, "courier_requested", message, customer_review_url(request, repair))
                if customer_request.courier_requested and customer_request.pickup_fee_payment_status == "pending" and previous_pickup_fee_status != "pending":
                    log_internal_notification_once(
                        repair,
                        "pickup_fee_pending",
                        f"قبض {repair.code} درخواست پیک دارد اما کرایه پیک هنوز پرداخت نشده است.",
                        customer_review_url(request, repair),
                    )
                if customer_request.courier_requested and customer_request.pickup_fee_payment_status == "postpaid" and previous_pickup_fee_status != "postpaid":
                    log_internal_notification_once(
                        repair,
                        "pickup_fee_postpaid",
                        f"کرایه پیک قبض {repair.code} به مبلغ {money_display(customer_request.pickup_fee_amount)} تومان به فاکتور اضافه شد و هنگام تحویل دریافت می‌شود.",
                        customer_review_url(request, repair),
                    )
                return redirect("short_repair_status", code=normalize_digits(repair.code))

    return render(
        request,
        "repairs/customer_review_public.html",
        {
            "repair": repair,
            "invoice": invoice,
            "customer_request": customer_request,
            "is_outsourced_repair": is_outsourced_repair,
            "outsource_workflow_pending": outsource_workflow_pending,
            "customer_actions_allowed": customer_actions_allowed,
            "errors": errors,
            "today_jalali": jalali_today_offset(0),
            "tomorrow_jalali": jalali_today_offset(1),
            "time_slots": pickup_time_slots(),
            "workshop": workshop,
            "pickup_fee_default": pickup_fee_default,
            "default_pickup_fee_policy": default_pickup_fee_policy,
            "pickup_fee_customer_can_choose": pickup_fee_customer_can_choose,
            "invoice_payable": invoice_payable,
            "device_model_image": device_model_image,
            "result_sms_with_price": result_sms_with_price,
            "combined_payment_total": invoice_payable + (safe_money(customer_request.pickup_fee_amount) if customer_request.pickup_fee_policy == "customer" else Decimal("0")),
            "combined_payment_available": bool(
                invoice_payable > 0
                and customer_request.courier_requested
                and customer_request.pickup_fee_policy == "customer"
                and customer_request.pickup_fee_payment_status == "pending"
                and safe_money(customer_request.pickup_fee_amount) > 0
            ),
            "active_gateways": active_gateways,
            "default_gateway": default_gateway,
            "feedback": feedback,
            "feedback_deadline": feedback_deadline,
            "customer_feedback_open": customer_feedback_open,
            "experience_issue_choices": experience_issue_choices,
            "customer_experience_form": customer_experience_form,
            "courier_mission": courier_mission,
            "courier_terms": (workshop.courier_terms or "").strip(),
            "payment_tenant_token": _repair_route_token(request, repair),
            
            "posted": request.POST if errors else {},
        },
    )

@login_required
def online_requests(request):
    status = request.GET.get("status", "")
    org = getattr(request, "organization", None)
    if not org or org.organization_type != Organization.TYPE_WORKSHOP or org.status not in {"trial", "active"}:
        return HttpResponseForbidden("این بخش فقط برای تعمیرگاه فعال در دسترس است.")
    now = timezone.now()
    display_cutoff = now - timedelta(days=3)
    offer_cutoff = now - timedelta(days=3)
    selected_city = (request.GET.get("city") or "").strip()[:80]
    selected_brand = (request.GET.get("brand") or "").strip()[:100]
    selected_model = (request.GET.get("model") or "").strip()[:100]
    tracking_code = normalize_online_tracking_search_code(request.GET.get("tracking_code"))
    start_jalali = (request.GET.get("start_jalali") or "").strip()[:12]
    end_jalali = (request.GET.get("end_jalali") or "").strip()[:12]
    start_date = parse_jalali_date(start_jalali)
    end_date = parse_jalali_date(end_jalali)
    filter_error = ""
    if start_jalali and not start_date:
        filter_error = "تاریخ شروع معتبر نیست؛ از تقویم شمسی انتخاب کنید."
    if end_jalali and not end_date:
        filter_error = "تاریخ پایان معتبر نیست؛ از تقویم شمسی انتخاب کنید."
    if start_date and end_date and start_date > end_date:
        filter_error = "تاریخ شروع باید قبل از تاریخ پایان باشد."
    requests_qs = (
        CustomerRepairRequest.objects.select_related("repair", "repair__device", "repair__device__customer")
        .filter(created_at__gte=display_cutoff)
        .order_by("-created_at")
    )
    # Leads/offers and connections are marketplace records. Repairs is a
    # tenant-installed app, so every query must explicitly use the controlled
    # default operational schema rather than the viewing workshop's schema.
    with _online_marketplace_schema_context():
        expired_ids = list(
            OnlineRepairLead.all_objects
            .filter(status__in=["proposal_open", "priced", "customer_notified", "matched"])
            .filter(Q(published_at__lte=offer_cutoff) | Q(published_at__isnull=True, created_at__lte=offer_cutoff))
            .values_list("id", flat=True)[:500]
        )
        if expired_ids:
            OnlineRepairLead.all_objects.filter(id__in=expired_ids).exclude(status="matched").update(status="expired", updated_at=now)
            OnlineRepairOffer.objects.filter(lead_id__in=expired_ids, status__in=["submitted", "seen"]).update(status="expired", updated_at=now)

        leads_qs = OnlineRepairLead.all_objects.filter(status="otp_sent", created_at__gte=display_cutoff).order_by("-created_at")
        quote_base = (
            OnlineRepairLead.all_objects
            .filter(status__in=["proposal_open", "priced", "customer_notified", "matched"], published_at__gt=offer_cutoff, published_at__lte=now)
        )
        available_filter_leads = OnlineRepairLead.all_objects.filter(
            Q(
                status__in=["proposal_open", "priced", "customer_notified", "matched"],
                published_at__gt=offer_cutoff,
                published_at__lte=now,
            )
            | Q(status="otp_sent", created_at__gte=display_cutoff)
            | Q(status="matched", connections__workshop_id=org.id, connections__status="active")
        ).distinct()
        city_choices = list(
            available_filter_leads.exclude(city="").values_list("city", flat=True).distinct().order_by("city")[:200]
        )
        brand_choices = list(
            available_filter_leads.exclude(device_brand="").values_list("device_brand", flat=True).distinct().order_by("device_brand")[:200]
        )
        model_choices = list(
            available_filter_leads.exclude(device_model="").values_list("device_model", flat=True).distinct().order_by("device_model")[:300]
        )
        quote_qs = (
            quote_base
            .prefetch_related("workshop_offers__workshop", "lead_issues")
            .order_by("-published_at", "-updated_at")
        )
        matched_base = OnlineRepairConnection.all_objects.filter(
            workshop_id=getattr(org, "id", None),
            status="active",
            lead__status="matched",
            established_at__gte=display_cutoff,
        )
        matched_count = matched_base.count()
        matched_qs = matched_base.select_related("lead", "offer", "customer_user").prefetch_related("lead__lead_issues").order_by("-established_at")
        connection_archive_count = OnlineRepairConnection.all_objects.filter(
            workshop_id=getattr(org, "id", None), established_at__lt=display_cutoff
        ).count()
        if tracking_code:
            quote_qs = quote_qs.filter(tracking_code__iexact=tracking_code)
            leads_qs = leads_qs.filter(tracking_code__iexact=tracking_code)
            matched_qs = matched_qs.filter(lead__tracking_code__iexact=tracking_code)
        if selected_city:
            quote_qs = quote_qs.filter(city__iexact=selected_city)
            leads_qs = leads_qs.filter(city__iexact=selected_city)
            matched_qs = matched_qs.filter(lead__city__iexact=selected_city)
            requests_qs = requests_qs.filter(repair__device__customer__city__iexact=selected_city)
        if selected_brand:
            quote_qs = quote_qs.filter(device_brand__iexact=selected_brand)
            leads_qs = leads_qs.filter(device_brand__iexact=selected_brand)
            matched_qs = matched_qs.filter(lead__device_brand__iexact=selected_brand)
            requests_qs = requests_qs.filter(repair__device__brand__iexact=selected_brand)
        if selected_model:
            quote_qs = quote_qs.filter(device_model__iexact=selected_model)
            leads_qs = leads_qs.filter(device_model__iexact=selected_model)
            matched_qs = matched_qs.filter(lead__device_model__iexact=selected_model)
            requests_qs = requests_qs.filter(repair__device__model__iexact=selected_model)
        if start_date:
            quote_qs = quote_qs.filter(published_at__date__gte=start_date)
            leads_qs = leads_qs.filter(created_at__date__gte=start_date)
            matched_qs = matched_qs.filter(lead__published_at__date__gte=start_date)
            requests_qs = requests_qs.filter(created_at__date__gte=start_date)
        if end_date:
            quote_qs = quote_qs.filter(published_at__date__lte=end_date)
            leads_qs = leads_qs.filter(created_at__date__lte=end_date)
            matched_qs = matched_qs.filter(lead__published_at__date__lte=end_date)
            requests_qs = requests_qs.filter(created_at__date__lte=end_date)
        if filter_error:
            quote_qs = quote_qs.none()
            leads_qs = leads_qs.none()
            matched_qs = matched_qs.none()
            requests_qs = requests_qs.none()
        if status in {"repair_market", "matched", "pending_fee", "paid_fee", "on_delivery"}:
            leads_qs = leads_qs.none()
        elif status == "courier":
            leads_qs = leads_qs.filter(delivery_method="courier")
        elif status == "unverified":
            leads_qs = leads_qs.filter(secretary_followup_required=True)
        if status in {"matched", "courier", "pending_fee", "paid_fee", "on_delivery", "unverified"}:
            quote_qs = quote_qs.none()
        if status not in {"", "matched", "unverified"}:
            matched_qs = matched_qs.none()

        online_leads = list(leads_qs[:80])
        quote_leads = list(quote_qs[:120])
        quote_rows = []
        current_org_id = getattr(org, "id", None)
        for lead in quote_leads:
            offers = list(lead.workshop_offers.all())
            my_offer = next((offer for offer in offers if offer.workshop_id == current_org_id), None)
            price_values = []
            for offer in offers:
                if offer.final_price_toman:
                    price_values.append(offer.final_price_toman)
                elif offer.price_min_toman:
                    price_values.append(offer.price_min_toman)
                if offer.price_max_toman:
                    price_values.append(offer.price_max_toman)
            quote_rows.append({
                "lead": lead,
                "issue_titles": [item.title_snapshot for item in lead.lead_issues.all() if item.title_snapshot],
                "offers_count": len(offers),
                "my_offer": my_offer,
                "price_min": min(price_values) if price_values else None,
                "price_max": max(price_values) if price_values else None,
                "expires_at": lead.offer_expires_at,
                "remaining_display": lead.offer_remaining_display,
                "can_quote": lead.is_offer_window_open,
            })

        matched_rows = list(matched_qs[:120])
        recent_unverified = OnlineRepairLead.all_objects.filter(status="otp_sent", created_at__gte=display_cutoff)
        recent_unverified_count = recent_unverified.count()
        recent_courier_unverified_count = recent_unverified.filter(delivery_method="courier").count()
        recent_secretary_unverified_count = recent_unverified.filter(secretary_followup_required=True).count()
        recent_market_count = quote_base.count()

    if status == "repair_market":
        requests_qs = requests_qs.none()
    elif status == "matched":
        requests_qs = requests_qs.none()
    elif status == "courier":
        requests_qs = requests_qs.filter(courier_requested=True)
    elif status == "pending_fee":
        requests_qs = requests_qs.filter(courier_requested=True, pickup_fee_payment_status="pending")
    elif status == "paid_fee":
        requests_qs = requests_qs.filter(courier_requested=True, pickup_fee_payment_status="paid")
    elif status == "on_delivery":
        requests_qs = requests_qs.filter(payment_method="on_delivery")
    elif status == "unverified":
        requests_qs = requests_qs.none()

    recent_requests = CustomerRepairRequest.objects.filter(created_at__gte=display_cutoff)
    counts = {
        "all": recent_requests.count() + recent_unverified_count + recent_market_count + matched_count,
        "repair_market": recent_market_count,
        "courier": recent_requests.filter(courier_requested=True).count() + recent_courier_unverified_count,
        "pending_fee": recent_requests.filter(courier_requested=True, pickup_fee_payment_status="pending").count(),
        "paid_fee": recent_requests.filter(courier_requested=True, pickup_fee_payment_status="paid").count(),
        "on_delivery": recent_requests.filter(payment_method="on_delivery").count(),
        "unverified": recent_secretary_unverified_count + matched_count,
        "matched": matched_count,
    }
    filter_query = request.GET.copy()
    filter_query.pop("status", None)
    filter_query_string = filter_query.urlencode()
    return render(
        request,
        "repairs/online_requests.html",
        {
            "online_requests": requests_qs[:120],
            "online_leads": online_leads,
            "quote_rows": quote_rows,
            "matched_rows": matched_rows,
            "connection_archive_count": connection_archive_count,
            "counts": counts,
            "active_status": status,
            "display_retention_days": 3,
            "filter_values": {
                "city": selected_city,
                "brand": selected_brand,
                "model": selected_model,
                "tracking_code": tracking_code,
                "start_jalali": start_jalali,
                "end_jalali": end_jalali,
            },
            "city_choices": city_choices,
            "brand_choices": brand_choices,
            "model_choices": model_choices,
            "filter_error": filter_error,
            "filter_query": filter_query_string,
        },
    )

@login_required
def online_connections_archive(request):
    """Accepted customer contacts older than the three-day inbox window."""
    from .security import organization_access_allowed, panel_capabilities_for_user
    organization = getattr(request, "organization", None)
    if (
        not organization
        or organization.organization_type != Organization.TYPE_WORKSHOP
        or organization.status not in {"trial", "active"}
        or not organization_access_allowed(request.user, organization.pk)
        or not panel_capabilities_for_user(request.user).get("repairs")
    ):
        return HttpResponseForbidden("اجازهٔ مشاهدهٔ بایگانی ارتباط‌های آنلاین را ندارید.")
    cutoff = timezone.now() - timedelta(days=3)
    with _online_marketplace_schema_context():
        connections = list(
            OnlineRepairConnection.all_objects.filter(
                workshop_id=organization.pk,
            )
            .filter(Q(established_at__lt=cutoff) | Q(status="closed"))
            .select_related("lead", "offer", "customer_user")
            .prefetch_related("lead__lead_issues")
            .order_by("-established_at")[:120]
        )
    return render(request, "repairs/online_connections_archive.html", {
        "connections": connections, "cutoff": cutoff, "display_limit": 120,
    })


@login_required
def network_notifications(request):
    """Operational network events, separate from SMS reports."""
    from .security import organization_access_allowed, panel_capabilities_for_user
    from devices.models import ImeiTheftSighting
    from saas.models import AuctionValuationAssignment, WorkshopOutsourceJob, WorkshopOutsourcePartner
    organization = getattr(request, "organization", None)
    if (
        not organization
        or organization.organization_type != Organization.TYPE_WORKSHOP
        or organization.status not in {"trial", "active"}
        or not organization_access_allowed(request.user, organization.pk)
        or not panel_capabilities_for_user(request.user).get("repairs")
    ):
        return HttpResponseForbidden("مرکز اعلان‌های شبکه برای پنل تعمیرگاه در دسترس است.")
    now = timezone.now()
    cutoff = now - timedelta(days=3)
    with public_schema_context():
        outsource_count = WorkshopOutsourceJob.objects.filter(
            target_organization_id=organization.pk, status="sent"
        ).count()
        partner_count = WorkshopOutsourcePartner.objects.filter(
            target_organization_id=organization.pk, status="pending"
        ).count()
        auction_count = AuctionValuationAssignment.objects.filter(
            assigned_organization_id=organization.pk, status="pending"
        ).count()
    with _online_marketplace_schema_context():
        online_count = OnlineRepairLead.all_objects.filter(
            status__in=["proposal_open", "priced", "customer_notified", "matched"],
            published_at__gt=cutoff, published_at__lte=now,
        ).count()
        archive_count = OnlineRepairConnection.all_objects.filter(
            workshop_id=organization.pk,
        ).filter(
            Q(established_at__lt=cutoff) | Q(status="closed")
        ).count()
    theft_sightings = list(
        ImeiTheftSighting.objects.filter(status="open")
        .only("id", "created_at", "repair_code")
        .order_by("-created_at")[:8]
    )
    items = [
        {"title": "واگذاری‌های ورودی", "description": "پذیرش‌های واگذارشده و دعوت‌های همکاری در انتظار بررسی.", "count": outsource_count, "secondary_count": partner_count, "secondary_label": "دعوت همکاری", "href": reverse("repairs:outsource_hub") + "?tab=incoming", "icon": "arrow-left-right"},
        {"title": "مزایده و کارشناسی", "description": "درخواست‌های کارشناسی ارجاع‌شده به تعمیرگاه شما.", "count": auction_count, "href": reverse("repairs:auction_valuation_requests"), "icon": "gavel"},
        {"title": "استعلام‌های جدید آنلاین", "description": "درخواست‌های باز قیمت‌دهی در سه روز اخیر.", "count": online_count, "href": reverse("repairs:online_requests") + "?status=repair_market", "icon": "smartphone"},
        {"title": "بایگانی ارتباط‌های آنلاین", "description": "ارتباط‌های تأییدشدهٔ قدیمی‌تر از سه روز.", "count": archive_count, "href": reverse("repairs:online_connections_archive"), "icon": "archive"},
        {"title": "گزارش‌های گوشی سرقتی", "description": "هشدارهای ثبت‌شده؛ اطلاعات تماس گزارش‌دهنده نمایش داده نمی‌شود.", "count": ImeiTheftSighting.objects.filter(status="open").count(), "href": reverse("repairs:create") + "#theft-alerts", "icon": "shield-alert"},
    ]
    return render(request, "repairs/network_notifications.html", {
        "network_notification_items": items, "theft_sightings": theft_sightings, "updated_at": now,
    })


@login_required
def online_repair_submit_offer(request, lead_public_id):
    if request.method != "POST":
        return redirect("repairs:online_requests")
    org = getattr(request, "organization", None)
    if not org or org.organization_type != Organization.TYPE_WORKSHOP or org.status not in {"trial", "active"}:
        return HttpResponseForbidden("فقط تعمیرگاه فعال می‌تواند برای پذیرش آنلاین قیمت ثبت کند.")
    try:
        final_price = _parse_online_quote_toman(request.POST.get("final_price_toman"))
        price_min = _parse_online_quote_toman(request.POST.get("price_min_toman"))
        price_max = _parse_online_quote_toman(request.POST.get("price_max_toman"))
    except ValueError:
        messages.error(request, "مبلغ واردشده معتبر نیست یا از سقف مجاز بیشتر است؛ مبلغ را فقط به تومان وارد کنید.")
        return redirect("repairs:online_requests")
    estimated_days = int(only_digits(request.POST.get("estimated_days")) or 0)
    warranty_days = int(only_digits(request.POST.get("warranty_days")) or 0)
    note = (request.POST.get("note") or "").strip()
    if final_price <= 0 and (price_min <= 0 or price_max <= 0):
        messages.error(request, "حداقل یک قیمت نهایی یا بازه قیمت معتبر وارد کنید.")
        return redirect("repairs:online_requests")
    if price_max and price_min and price_max < price_min:
        price_min, price_max = price_max, price_min
    notify_customer_sms = request.POST.get("notify_customer_sms") == "on"
    expired = False
    with _online_marketplace_schema_context():
        with transaction.atomic():
            lead = get_object_or_404(
                OnlineRepairLead.all_objects.select_for_update(),
                public_id=lead_public_id,
                status__in=["proposal_open", "priced", "customer_notified", "matched"],
            )
            if not lead.is_offer_window_open:
                if lead.status != "matched" or not OnlineRepairConnection.all_objects.filter(lead=lead, status="active").exists():
                    lead.status = "expired"
                    lead.save(update_fields=["status", "updated_at"])
                OnlineRepairOffer.objects.filter(
                    lead=lead, status__in=["submitted", "seen"]
                ).update(status="expired", updated_at=timezone.now())
                expired = True
                offer = None
            else:
                prior_offer = OnlineRepairOffer.objects.filter(lead=lead, workshop=org).first()
                preserve_accepted = bool(
                    prior_offer
                    and (
                        prior_offer.status == "accepted"
                        or lead.selected_offer_id == prior_offer.pk
                        or OnlineRepairConnection.all_objects.filter(
                            lead=lead, offer=prior_offer, status="active"
                        ).exists()
                    )
                )
                offer, _created = OnlineRepairOffer.objects.update_or_create(
                    lead=lead,
                    workshop=org,
                    defaults={
                        "created_by": request.user,
                        "price_min_toman": price_min,
                        "price_max_toman": price_max,
                        "final_price_toman": final_price,
                        "estimated_days": estimated_days,
                        "warranty_days": warranty_days,
                        "workshop_city": org.city or "",
                        "workshop_rating": Decimal(str((org.metadata or {}).get("rating", 0) or 0)),
                        "rating_count": int((org.metadata or {}).get("rating_count", 0) or 0),
                        "distance_km": (Decimal("0") if lead.city and org.city and lead.city == org.city else None),
                        "note": note,
                        "status": "accepted" if preserve_accepted else "submitted",
                        "notify_after": None,
                        "customer_sms_requested": notify_customer_sms,
                    },
                )
                if lead.status == "proposal_open":
                    lead.status = "priced"
                    lead.save(update_fields=["status", "updated_at"])
    if expired:
        messages.error(request, "مهلت سه‌روزه قیمت‌دهی این درخواست پایان یافته است.")
        return redirect("repairs:online_requests")
    if notify_customer_sms:
        provider = SmsProviderSetting.current()
        sms_text = (
            f"{lead.customer_name} عزیز؛ {org.name} برای تعمیر {lead.device_brand} {lead.device_model} "
            f"پیشنهاد {offer.display_price} ثبت کرد. مشاهده پیشنهادها: "
            f"iranfixit.ir/er/{lead.tracking_code}"
        )
        sms_result = send_sms(
            provider, lead.phone, sms_text, refresh_balance=True, organization=org, charge_wallet=True
        )
        with _online_marketplace_schema_context():
            offer = OnlineRepairOffer.objects.get(pk=offer.pk)
            offer.customer_sms_message_id = sms_result.message_id or ""
            offer.customer_sms_cost_toman = sms_result.provider_cost_toman or sms_result.charged_amount_toman or Decimal("0")
            offer.customer_sms_error = "" if sms_result.success else (sms_result.error or "ارسال پیامک ناموفق بود")[:500]
            offer.customer_sms_sent_at = timezone.now() if sms_result.success else None
            offer.notified_at = offer.customer_sms_sent_at
            offer.save(update_fields=[
                "customer_sms_message_id", "customer_sms_cost_toman", "customer_sms_error",
                "customer_sms_sent_at", "notified_at", "updated_at",
            ])
        if sms_result.success:
            messages.success(request, f"پیامک پیشنهاد ارسال شد و {int(offer.customer_sms_cost_toman or 0):,} تومان از اعتبار پیامک پنل کسر شد.")
        else:
            messages.warning(request, f"پیشنهاد ثبت شد، اما پیامک ارسال نشد: {offer.customer_sms_error}")
    if lead.customer_user_id:
        publish(
            [user_group(lead.customer_user_id)],
            title="پیشنهاد جدید تعمیرگاه",
            message=f"{org.name} برای تعمیر {lead.device_brand} {lead.device_model} پیشنهاد {offer.display_price} ثبت کرد.",
            level="success",
            link="/account/#my-offers",
            event="online_repair_offer",
        )
    messages.success(request, "پیشنهاد قیمت تعمیرگاه ثبت شد و کاربر آن را در پنل خود می‌بیند.")
    return redirect("repairs:online_requests")


def _parse_online_quote_toman(value):
    """Parse a whole-toman quote from Persian, Arabic, or western digits.

    Toman quotes are whole amounts. Grouping characters, currency labels, and
    whitespace are intentionally ignored, and a bounded digit count prevents
    accidental overflow of the DecimalFields used by offers.
    """
    raw = str(value or "").translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "۰۱۲۳۴۵۶۷۸۹"))
    normalized = normalize_digits(raw)
    digits = re.sub(r"\D", "", normalized)
    if len(digits) > 12:
        raise ValueError("quote amount exceeds the supported range")
    return Decimal(digits or "0")

__all__ = ['issue_catalog_context', 'create_repair_from_online_lead', '_online_catalog_selection_valid', '_send_online_repair_otp', 'online_repair_request', 'online_repair_tracking', 'online_request_dispatch_courier', 'online_request_start_repair', '_resolve_short_repair_tenant', '_repair_route_token', '_align_public_repair_relationships', '_repair_tracking_session_key', '_repair_tracking_otp_session_key', '_repair_tracking_phone_candidates', '_repair_tracking_access_granted', '_repair_tracking_gate', '_render_short_tracking_in_schema', '_dispatch_short_tracking', 'customer_review', 'customer_review_details', '_customer_review_current_schema', 'online_requests', 'online_repair_submit_offer']
