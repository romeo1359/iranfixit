"""Public stolen-device registration API built on the existing legal workflow."""
from __future__ import annotations

import re
import secrets
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from billing.gateways import GatewayError, start_payment, zarinpal_interstitial_url
from billing.models import PaymentGatewaySetting
from config.api_common import ApiError, api_view, request_data, response, scalar
from devices.models import ImeiReport
from repairs.models import TheftReportPayment
from repairs.otp_service import consume_challenge, verified_challenge
from repairs.public_site_views import (
    _create_theft_report_from_payload,
    _notify_theft_superadmins,
    _public_site_absolute,
    _send_theft_tracking_message,
    _theft_setting_snapshot,
    theft_imei_identity,
)
from repairs.view_support import (
    is_valid_iranian_national_code,
    normalize_digits,
    normalize_phone,
    only_digits,
)
from saas.models import PlatformCatalogItem


def _payment_destination(payment):
    setting = payment.gateway_setting
    if setting.gateway in {"sep", "sadad"}:
        return {"mode": "form", "url": setting.payment_url, "fields": {"Token": payment.token}}
    if setting.gateway == "mellat":
        return {"mode": "form", "url": setting.payment_url, "fields": {"RefId": payment.token}}
    if setting.gateway == "zarinpal":
        return {
            "mode": "redirect",
            "url": zarinpal_interstitial_url(payment.token, sandbox=bool(setting.sandbox)),
            "fields": {},
        }
    if setting.gateway == "zibal":
        return {"mode": "redirect", "url": f"{setting.payment_url.rstrip('/')}/{payment.token}", "fields": {}}
    raise ApiError("payment_resume_unavailable", "امکان ادامه تراکنش قبلی وجود ندارد.", 409)


def _device_catalog():
    rows = PlatformCatalogItem.objects.filter(
        is_active=True, item_type__in=["device_brand", "device_model"]
    ).order_by("parent_name", "sort_order", "name")
    brands = []
    models = {}
    for row in rows:
        if row.item_type == "device_brand" and row.name:
            brands.append(row.name)
        elif row.item_type == "device_model" and row.name:
            models.setdefault(row.parent_name or "", []).append(row.name)
    return list(dict.fromkeys(brands)), models


@api_view(["GET"])
def theft_config(request):
    setting = _theft_setting_snapshot()
    brands, models = _device_catalog()
    return response({
        "enabled": setting["is_enabled"],
        "ready": bool(setting["is_enabled"] and (not setting["payment_required"] or setting["price_toman"] > 0)),
        "service_title": setting["service_title"],
        "payment": {
            "required": setting["payment_required"],
            "amount_toman": scalar(setting["price_toman"]),
        },
        "validity_days": setting["base_validity_days"],
        "renewal": {
            "months": setting["renewal_months"],
            "amount_toman": scalar(setting["renewal_price_toman"]),
            "reminder_days_before": setting["renewal_reminder_days_before"],
        },
        "terms": {"version": setting["terms_version"], "text": setting["terms_text"]},
        "catalog": {"brands": brands, "models_by_brand": models},
        "otp": {"purpose": "theft_report"},
    })


def _validated_payload(data):
    fields = {}
    imei = only_digits(data.get("imei"))
    phone = normalize_phone(data.get("reporter_phone"))
    national_code = only_digits(data.get("national_code"))
    name = normalize_digits(data.get("reporter_name") or "").strip()
    if len(imei) != 15:
        fields["imei"] = "IMEI باید دقیقاً ۱۵ رقم باشد."
    if not re.fullmatch(r"09\d{9}", phone or ""):
        fields["reporter_phone"] = "شماره موبایل معتبر نیست."
    if not is_valid_iranian_national_code(national_code):
        fields["national_code"] = "کد ملی معتبر نیست."
    if len(name) < 3:
        fields["reporter_name"] = "نام و نام خانوادگی را کامل وارد کنید."
    if data.get("terms_accepted") is not True:
        fields["terms_accepted"] = "پذیرش صریح قوانین الزامی است."

    identity = theft_imei_identity(imei) if len(imei) == 15 else None
    brand = normalize_digits(data.get("device_brand") or "").strip()
    model = normalize_digits(data.get("device_model") or "").strip()
    if identity:
        brand = identity.get("brand") or brand
        model = identity.get("model") or identity.get("marketing_name") or identity.get("technical_model") or model
    elif len(imei) == 15:
        brands, models = _device_catalog()
        if not brand or not model:
            fields["device_model"] = "پس از عدم تشخیص IMEI، برند و مدل باید از مخزن انتخاب شود."
        elif brands and (brand not in brands or model not in set(models.get(brand, []))):
            fields["device_model"] = "ترکیب برند و مدل در مخزن سامانه معتبر نیست."

    try:
        latitude = Decimal(str(data.get("latitude") or ""))
        longitude = Decimal(str(data.get("longitude") or ""))
        if not (Decimal("24") <= latitude <= Decimal("40") and Decimal("43") <= longitude <= Decimal("64")):
            raise InvalidOperation
    except (InvalidOperation, TypeError):
        fields["location"] = "مختصات تقریبی رخداد در محدوده ایران الزامی است."
        latitude = longitude = None
    location_address = normalize_digits(data.get("location_address") or "").strip()
    if len(location_address) < 5:
        fields["location_address"] = "نشانی محل رخداد را از روی نقشه دریافت یا دستی کامل کنید."
    if fields:
        raise ApiError("validation_error", "اطلاعات گزارش کامل یا معتبر نیست.", 422, fields)
    return {
        "imei": imei,
        "device_brand": brand,
        "device_model": model,
        "device_source": (identity or {}).get("source") or "catalog_manual",
        "is_device_verified": bool(identity),
        "title": normalize_digits(data.get("title") or "").strip() or f"گزارش سرقت {brand} {model}".strip(),
        "description": normalize_digits(data.get("description") or "").strip(),
        "reporter_name": name,
        "reporter_phone": phone,
        "workshop_contact_visible": data.get("workshop_contact_visible") is True,
        "national_code": national_code,
        "police_tracking_code": normalize_digits(data.get("police_tracking_code") or "").strip(),
        "police_reported": data.get("police_reported") is True,
        "incident_kind": data.get("incident_kind") if data.get("incident_kind") in {"stolen", "lost"} else "stolen",
        "lost_at": normalize_digits(data.get("lost_at") or "").strip(),
        "location_address": location_address,
        "latitude": str(latitude),
        "longitude": str(longitude),
    }


@api_view(["POST"])
def theft_reports(request):
    data = request_data(request)
    setting = _theft_setting_snapshot()
    if not setting["is_enabled"]:
        raise ApiError("service_disabled", "ثبت گزارش سرقت موقتاً غیرفعال است.", 503)
    payload = _validated_payload(data)
    challenge = verified_challenge(str(data.get("otp_token") or "").strip(), payload["reporter_phone"], "theft_report")
    if not challenge:
        raise ApiError("otp_required", "شماره موبایل باید با کد یکبارمصرف تأیید شود.", 422, {"otp_token": "توکن تأییدشده معتبر نیست."})

    ImeiReport.objects.filter(
        imei=payload["imei"], report_type=ImeiReport.THEFT, is_active=True, valid_until__lte=timezone.now()
    ).update(is_active=False)
    duplicate = ImeiReport.objects.filter(imei=payload["imei"], report_type=ImeiReport.THEFT).filter(
        Q(approval_status="pending") | Q(approval_status="approved", is_active=True, valid_until__gt=timezone.now())
    ).first()
    if duplicate:
        same_owner = (
            secrets.compare_digest(normalize_phone(duplicate.reporter_phone), payload["reporter_phone"])
            and secrets.compare_digest(only_digits(duplicate.national_code), payload["national_code"])
        )
        if same_owner:
            consume_challenge(challenge)
            return response({"created": False, "tracking_code": duplicate.tracking_code, "status": duplicate.approval_status})
        raise ApiError("imei_already_reported", "برای این IMEI گزارش فعال یا در انتظار بررسی وجود دارد.", 409)

    if setting["payment_required"]:
        if setting["price_toman"] <= 0:
            raise ApiError("pricing_unavailable", "تعرفه ثبت گزارش تنظیم نشده است.", 503)
        gateway = PaymentGatewaySetting.active().filter(is_default=True).first() or PaymentGatewaySetting.active().first()
        if not gateway or not gateway.is_configured:
            raise ApiError("gateway_unavailable", "درگاه پرداخت گزارش سرقت آماده نیست.", 503)
        try:
            with transaction.atomic():
                TheftReportPayment.objects.filter(
                    imei=payload["imei"], status__in=["created", "pending"], token="",
                    created_at__lt=timezone.now() - timedelta(minutes=20),
                ).update(status="expired")
                pending = TheftReportPayment.objects.select_for_update().filter(
                    imei=payload["imei"], status__in=["created", "pending"]
                ).select_related("gateway_setting").first()
                if pending and pending.token:
                    consume_challenge(challenge)
                    return response({
                        "created": False,
                        "payment_id": str(pending.public_id),
                        "payment": _payment_destination(pending),
                    })
                if pending:
                    raise ApiError("payment_in_progress", "برای این IMEI یک پرداخت در حال ایجاد است.", 409)
                payment = TheftReportPayment(
                    imei=payload["imei"], customer_name=payload["reporter_name"],
                    customer_phone=payload["reporter_phone"], gateway_setting=gateway,
                    gateway_code=gateway.gateway, amount_toman=setting["price_toman"], status="pending",
                    organization=getattr(request, "organization", None),
                )
                payment.set_form_payload(payload)
                payment.save()
                consume_challenge(challenge)
        except IntegrityError as exc:
            raise ApiError("payment_in_progress", "از ایجاد پرداخت تکراری جلوگیری شد.", 409) from exc

        callback_url = _public_site_absolute(
            request, reverse("public_theft_payment_callback", kwargs={"public_id": payment.public_id})
        )
        if not callback_url.startswith("https://") and not gateway.sandbox:
            payment.status = "failed"
            payment.failure_message = "درگاه واقعی به Callback امن HTTPS نیاز دارد."
            payment.save(update_fields=["status", "failure_message", "updated_at"])
            raise ApiError("secure_callback_required", payment.failure_message, 503)
        try:
            started = start_payment(gateway, payment, callback_url, payload["reporter_phone"])
        except GatewayError as exc:
            payment.failure_message = (exc.message or "شروع پرداخت قطعی نشد.")[:500]
            payment.response_payload = exc.raw if isinstance(exc.raw, dict) else {"raw": str(exc.raw or "")[:1000]}
            payment.save(update_fields=["failure_message", "response_payload", "updated_at"])
            raise ApiError("gateway_start_failed", payment.failure_message, 502) from exc
        payment.token = started.token[:300]
        payment.authority = started.token[:180] if gateway.gateway == "zarinpal" else ""
        payment.request_payload = started.safe_request
        payment.response_payload = started.raw
        payment.save(update_fields=["token", "authority", "request_payload", "response_payload", "updated_at"])
        destination = (
            {"mode": "form", "url": started.form_action, "fields": started.form_fields}
            if started.form_action else {"mode": "redirect", "url": started.redirect_url, "fields": {}}
        )
        return response({
            "created": True,
            "payment_id": str(payment.public_id),
            "amount_toman": scalar(payment.amount_toman),
            "payment": destination,
        }, status=202)

    with transaction.atomic():
        report, created = _create_theft_report_from_payload(request, payload)
        consume_challenge(challenge)
    sms_result = None
    if created:
        sms_result = _send_theft_tracking_message(request, report)
        _notify_theft_superadmins(request, report=report)
    return response({
        "created": created,
        "tracking_code": report.tracking_code,
        "status": report.approval_status,
        "valid_until": scalar(report.valid_until),
        "tracking_sms_sent": bool(sms_result.success) if sms_result else None,
    }, status=201 if created else 200)


@api_view(["GET"])
def theft_report_status(request, tracking_code):
    report = ImeiReport.objects.filter(tracking_code=str(tracking_code).strip().upper(), report_type=ImeiReport.THEFT).first()
    phone = normalize_phone(request.headers.get("X-Owner-Phone"))
    otp_token = str(request.headers.get("X-OTP-Token") or "").strip()
    try:
        challenge = verified_challenge(otp_token, phone, "theft_report") if phone and otp_token else None
    except (DjangoValidationError, ValueError):
        challenge = None
    if (
        not report or not challenge or
        not secrets.compare_digest(normalize_phone(report.reporter_phone), phone)
    ):
        # One response prevents enumeration of valid tracking codes.
        raise ApiError("report_not_found", "گزارشی با این اطلاعات پیدا نشد.", 404)
    imei = only_digits(report.imei)
    masked_imei = f"{imei[:8]}***{imei[-4:]}" if len(imei) == 15 else ""
    return response({
        "tracking_code": report.tracking_code,
        "imei": masked_imei,
        "device": {"brand": report.device_brand, "model": report.device_model, "verified": report.is_device_verified},
        "incident_kind": report.incident_kind,
        "approval_status": report.approval_status,
        "active": report.has_valid_alert,
        "valid_until": scalar(report.valid_until),
        "created_at": scalar(report.created_at),
        "sightings_count": report.sightings.count(),
    })
