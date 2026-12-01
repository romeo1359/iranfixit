"""Shared imports, constants, and cross-domain view helpers.

Generated from the former monolithic ``repairs.views`` module.
"""

import json

import uuid

import hashlib

import logging

import random

import secrets

import re

import sqlite3

import time

from functools import lru_cache

from pathlib import Path

from xml.sax.saxutils import escape as xml_escape

import json as _json

from urllib.error import URLError, HTTPError

from urllib.parse import urlencode

from urllib.request import Request, urlopen

from datetime import date, datetime, timedelta

from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, connection, models, transaction

from django.db.models import Avg, Count, F, Max, Min, Prefetch, Q, Sum, Value

from django.contrib import messages

from django.contrib.auth import authenticate, login, logout

from django.contrib.auth.models import Group, User

from django.contrib.auth.password_validation import validate_password

from django.contrib.auth.decorators import login_required

from django.http import Http404, HttpResponse, HttpResponseForbidden, HttpResponseNotAllowed, JsonResponse

import csv

import io

from django.shortcuts import get_object_or_404, redirect, render

from django.urls import reverse

from django.utils.http import url_has_allowed_host_and_scheme

from django.utils import timezone

from django.conf import settings

from django.core import signing

from django.core.cache import cache

from django.core.exceptions import SuspiciousOperation, ValidationError

from django.core.management import call_command

from django.core.management.base import CommandError

from django.core.paginator import Paginator

from django.db.models.functions import Replace

from django.views.decorators.http import require_GET, require_http_methods, require_POST

from django.views.decorators.csrf import csrf_exempt

from django.views.decorators.cache import never_cache

from django.views.decorators.debug import sensitive_post_parameters

from config.upload_security import validate_image_upload

from config.input_security import validate_plain_text, safe_user_text

try:
    import jdatetime
except Exception:  # pragma: no cover - optional runtime fallback
    jdatetime = None

from billing.models import AccountParty, BankAccount, CardReader, CashBox, Check, FinancialTransaction, Invoice, InventoryInvoice, InventoryInvoiceLine, PaymentGatewaySetting, PaymentTransaction

from billing.gateways import GatewayError, start_payment, verify_payment

from customers.models import Customer

from devices.models import Device, ImeiReport, ImeiTheftSighting, TacDeviceIdentity

from repairs.management.commands.import_legacy_users import (
    clean_national_code as legacy_clean_national_code,
    clean_text as legacy_clean_text,
    iter_tuple_bodies as legacy_iter_tuple_bodies,
    parse_datetime as legacy_parse_datetime,
    parse_sql_row as legacy_parse_sql_row,
)

from technicians.models import Technician

from .security import panel_capabilities_for_user, panel_role_for_user

from .chat_moderation import validate_chat_message

from .otp_service import consume_challenge, create_and_send_otp, verified_challenge, verify_otp

from .server_captcha import issue_captcha, verify_captcha

from .sms_service import get_sms_balance, send_sms

from .sms_templates import (
    SMS_ALLOWED_VARIABLES,
    SMS_VARIABLE_LABELS,
    default_sms_templates,
    ensure_default_sms_templates,
    render_sms_body,
    render_configured_sms,
    sms_template_for_code,
    sms_pattern_variable_order,
    sms_template_variables,
    validate_sms_template_payload,
)

from saas.analytics.catalog import match_active_device_type, normalize_device_type_key

from saas.models import AccountProfile, AuctionValuationAssignment, MasterItemAdoption, Organization, OrganizationMembership, PlatformAdvertisement, PlatformAISetting, PlatformAuditLog, PlatformBrandingSetting, PlatformHomeHero, PlatformImeiProviderSetting, PlatformNewsItem, PlatformTrustBadge, SaasPurchaseInvoice, SubscriptionPlan, PlatformCatalogItem, PlatformImeiIdentity, PlatformTacIdentity, TheftReportSetting

from saas.context import reset_current_organization_id, set_current_organization_id, without_tenant_filter

from saas.advertising import rotate_ad_sequence

from saas.webpush import send_to_users

from saas.services import accepted_technician_membership_rows, active_internal_technician_membership_rows, ensure_default_plans, repair_acceptance_limit_state, role_home_url, has_module_access, active_module_codes_for, unique_org_slug, approve_profile_on_public_schema, activate_profile_without_blocking, provisioning_state, subscription_state_for, business_organization_for_user, append_technician_relationship_alert, consume_technician_relationship_alerts, public_schema_context, reconcile_technician_membership_record, reconcile_workshop_owner_technician, tenant_schema_context

from .models import AIRepairGuidance, AuctionBid, AuctionBuyerInquiry, AuctionImage, AuctionItem, AuctionPartMatch, AuctionView, CustomerRepairRequest, InventoryCategory, InventoryMovement, InventoryPart, InventoryReturn, IranCity, IranProvince, OnlineRepairConnection, OnlineRepairLead, OnlineRepairOffer, OtpChallenge, PartOffer, PartRequest, PartRequestChatMessage, PartSeller, PersonProfile, PublicRegistrationRequest, Repair, RepairAttachment, RepairFeedback, RepairFinancialSetting, RepairIssueCategory, RepairIssueCost, RepairIssueOption, RepairNotification, RepairWarranty, SmsProviderSetting, SmsScenarioPreference, SmsTemplate, TheftReportPayment, WarrantyClaim, WarrantyPlan, WarrantyRenewal, WorkshopProfile

from .inventory_service import post_stock_movement

from .part_chat import CLOSED_STATUS_REASONS, ensure_part_chat_closed_message, part_chat_state, participant_user_ids, serialize_state, unread_part_chat_summary

from .realtime import organization_group, publish, publish_part_chat_state, user_group

from .device_catalog import brand_options, model_options, search_devices

from .catalog_names import normalize_catalog_model_name

from .geocoding import forward_geocode, reverse_geocode

from .geography import canonical_iran_location, iran_location_catalog, province_city_choices, valid_iran_location

from .imei_flow import (
    ImeiFlowTrace,
    IMEI_OFF_VALUE,
    cache_identity,
    l1_get as imei_l1_get,
    l1_set as imei_l1_set,
    l2_get as imei_l2_get,
    normalize_imei_for_storage,
    normalize_imei_input,
    validate_imei,
)

EN_TO_PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

logger = logging.getLogger("iranfixit.repairs")

TAC_CATALOG = {
    # TAC catalog fallback.
    "35587066": {"brand": "Samsung", "model": "Galaxy A32"},
    "35538270": {"brand": "Apple", "model": "iPhone"},
    "35209900": {"brand": "Samsung", "model": "Galaxy"},
    "86804005": {"brand": "Xiaomi", "model": "Redmi"},
}

SAMSUNG_MARKETING_ALIASES = {
    "SM-S928": "Galaxy S24 Ultra",
    "SM-S926": "Galaxy S24+",
    "SM-S921": "Galaxy S24",
    "SM-S918": "Galaxy S23 Ultra",
    "SM-S916": "Galaxy S23+",
    "SM-S911": "Galaxy S23",
    "SM-S908": "Galaxy S22 Ultra",
    "SM-S906": "Galaxy S22+",
    "SM-S901": "Galaxy S22",
    "SM-F956": "Galaxy Z Fold6",
    "SM-F946": "Galaxy Z Fold5",
    "SM-F936": "Galaxy Z Fold4",
    "SM-F741": "Galaxy Z Flip6",
    "SM-F731": "Galaxy Z Flip5",
    "SM-F721": "Galaxy Z Flip4",
}

def marketing_alias_for_model(brand, model):
    text = (model or "").upper().replace(" ", "")
    brand_text = (brand or "").lower()
    if "samsung" in brand_text or text.startswith("SM-"):
        for prefix, alias in SAMSUNG_MARKETING_ALIASES.items():
            if text.startswith(prefix):
                return alias
    return ""

def decorate_model_with_alias(brand, model):
    model = (model or "").strip()
    alias = marketing_alias_for_model(brand, model)
    if alias and alias.lower() not in model.lower():
        return f"{model} - {alias}" if model else alias
    return model

@lru_cache(maxsize=1)
def load_local_tac_catalog():
    """Load small workshop-maintained TAC overrides from JSON once per process."""
    path = getattr(settings, "IMEI_TAC_LOCAL_FILE", "") or str(Path(__file__).resolve().parent / "data" / "tac_catalog.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = _json.load(fh)
    except (OSError, ValueError):
        return {}
    cleaned = {}
    if isinstance(data, dict):
        iterable = data.items()
    elif isinstance(data, list):
        iterable = ((str(x.get("tac", "")), x) for x in data if isinstance(x, dict))
    else:
        iterable = []
    for tac, payload in iterable:
        tac = only_digits(str(tac))[:8]
        if len(tac) != 8 or not isinstance(payload, dict):
            continue
        brand = (payload.get("brand") or payload.get("manufacturer") or "").strip()
        model = (payload.get("model") or payload.get("name") or "").strip()
        model = decorate_model_with_alias(brand, model)
        if brand or model:
            cleaned[tac] = {"brand": brand, "model": model}
    return cleaned

@lru_cache(maxsize=4096)
def lookup_bundled_tac(tac):
    """Read one TAC from the bundled read-only catalogue without loading it into RAM."""
    tac = only_digits(tac)[:8]
    if len(tac) != 8:
        return None
    default_path = Path(__file__).resolve().parent / "data" / "tac_catalog.db"
    path = Path(getattr(settings, "IMEI_TAC_SQLITE_FILE", "") or default_path)
    if not path.exists():
        return None
    try:
        with sqlite3.connect(str(path), timeout=1) as conn:
            conn.execute("PRAGMA query_only = ON")
            row = conn.execute(
                "SELECT brand, model, specs FROM tac_device WHERE tac = ? LIMIT 1",
                (tac,),
            ).fetchone()
    except (sqlite3.Error, OSError):
        return None
    if not row:
        return None
    brand, model, specs = (str(value or "").strip() for value in row)
    if not (brand or model):
        return None
    return {
        "brand": brand.title() if brand.isupper() else brand,
        "model": decorate_model_with_alias(brand, model),
        "specs": specs,
        "source": "bundled_tac",
    }

def normalize_digits(value):
    return (value or "").translate(PERSIAN_DIGITS).strip()

def bounded_device_text(value, max_length):
    """Normalize untrusted catalogue/provider text before persistence."""
    return re.sub(r"\s+", " ", normalize_digits(str(value or ""))).strip()[:max_length]

def compact_search_value(value):
    value = normalize_digits(value or "").replace("ي", "ی").replace("ك", "ک").casefold()
    return re.sub(r"[\s\u200c\u200d\u200e\u200f\-_./]+", "", value)

def compact_db_expression(field_name):
    expression = Replace(
        Replace(F(field_name), Value("ي"), Value("ی")),
        Value("ك"),
        Value("ک"),
    )
    for token in (" ", "\u200c", "\u200d", "\u200e", "\u200f", "-", "_", "/", "."):
        expression = Replace(expression, Value(token), Value(""))
    return expression

def only_digits(value):
    return re.sub(r"\D", "", normalize_digits(value))


def canonical_iran_mobile(value):
    """Return an Iranian mobile in canonical ``09xxxxxxxxx`` form when possible.

    Legacy imports may contain Persian/Arabic digits, +98/0098 prefixes or
    presentation separators. Keeping the canonicalization in one place makes
    private customer lookup and smart search agree with each other.
    """
    digits = only_digits(value)
    if digits.startswith("0098") and len(digits) == 14:
        digits = "0" + digits[4:]
    elif digits.startswith("98") and len(digits) == 12:
        digits = "0" + digits[2:]
    elif digits.startswith("9") and len(digits) == 10:
        digits = "0" + digits
    return digits


def iran_mobile_search_variants(value):
    """Compact DB/search variants for one Iranian mobile number."""
    canonical = canonical_iran_mobile(value)
    if not re.fullmatch(r"09\d{9}", canonical or ""):
        digits = only_digits(value)
        return tuple(dict.fromkeys(x for x in (digits, digits.lstrip("+")) if x))
    national = canonical[1:]
    return tuple(dict.fromkeys((canonical, national, f"98{national}", f"0098{national}")))


def compact_phone_db_expression(field_name):
    """Normalize stored phone formatting inside SQL for legacy-compatible lookup."""
    expression = F(field_name)
    for source, target in zip("۰۱۲۳۴۵۶۷۸۹", "0123456789"):
        expression = Replace(expression, Value(source), Value(target))
    for source, target in zip("٠١٢٣٤٥٦٧٨٩", "0123456789"):
        expression = Replace(expression, Value(source), Value(target))
    for token in (" ", "\u200c", "\u200d", "\u200e", "\u200f", "-", "_", "/", ".", "+", "(", ")"):
        expression = Replace(expression, Value(token), Value(""))
    return expression

def is_persian_business_name(value):
    value = normalize_digits(value or "").strip()
    return bool(re.fullmatch(r"[A-Za-z0-9\u0600-\u06FF\s\u200c\-_.&()]+", value))

def is_persian_person_name(value):
    value = normalize_digits(value or "").strip()
    return bool(re.fullmatch(r"[\u0600-\u06FF\s\u200c]+", value))

def contains_persian_letters(value):
    return bool(re.search(r"[\u0600-\u06FF]", value or ""))

IMEI_BRAND_PREFIXES = (
    ("samsung electronics", "Samsung"),
    ("samsung", "Samsung"),
    ("apple inc", "Apple"),
    ("apple", "Apple"),
    ("xiaomi", "Xiaomi"),
    ("redmi", "Xiaomi"),
    ("poco", "Xiaomi"),
    ("huawei", "Huawei"),
    ("honor", "Honor"),
    ("oneplus", "OnePlus"),
    ("google", "Google"),
    ("motorola", "Motorola"),
    ("nokia", "Nokia"),
    ("sony", "Sony"),
    ("oppo", "Oppo"),
    ("realme", "Realme"),
    ("vivo", "Vivo"),
    ("zte", "ZTE"),
    ("asus", "ASUS"),
    ("lenovo", "Lenovo"),
    ("lg", "LG"),
    ("nothing", "Nothing"),
)

def _imei_normalized_key(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())

def _imei_payload_candidates(data):
    """Yield nested provider dictionaries without trusting one response schema."""
    seen = set()
    stack = [data]
    while stack:
        value = stack.pop()
        marker = id(value)
        if marker in seen:
            continue
        seen.add(marker)
        if isinstance(value, dict):
            yield value
            stack.extend(value.values())
        elif isinstance(value, (list, tuple)):
            stack.extend(value)

def _imei_payload_value(payload, keys):
    normalized = {_imei_normalized_key(key): value for key, value in payload.items()}
    for key in keys:
        value = normalized.get(_imei_normalized_key(key))
        if value is None or isinstance(value, (dict, list, tuple)):
            continue
        value = str(value).strip()
        if value and value.casefold() not in {"null", "none", "unknown", "n/a", "false"}:
            return value
    return ""

def _split_combined_device_label(label):
    """Turn provider values such as ``Apple iPhone 13`` into brand/model."""
    clean = re.sub(r"\s+", " ", str(label or "").strip(" -–—:|"))
    lowered = clean.casefold()
    for prefix, canonical in IMEI_BRAND_PREFIXES:
        if lowered == prefix or lowered.startswith(prefix + " ") or lowered.startswith(prefix + "-"):
            model = clean[len(prefix):].strip(" -–—:|")
            return canonical, model
    # Common provider result: ``Samsung / SM-A546E`` or ``Apple: iPhone 14``.
    parts = [part.strip() for part in re.split(r"\s*[/|:]\s*", clean, maxsplit=1)]
    if len(parts) == 2:
        first = parts[0].casefold()
        for prefix, canonical in IMEI_BRAND_PREFIXES:
            if first == prefix:
                return canonical, parts[1]
    return "", clean

def _extract_imei_identity(data):
    if isinstance(data, str):
        brand, model = _split_combined_device_label(data)
        if brand and model:
            return {
                "brand": brand,
                "model": decorate_model_with_alias(brand, model),
                "technical_model": model,
                "marketing_name": normalize_catalog_model_name(model, brand),
            }
    brand_keys = (
        "brand", "brandName", "manufacturer", "manufacturerName", "make", "vendor",
        "deviceBrand", "device_brand",
    )
    model_keys = (
        "model", "modelName", "model_number", "modelNumber", "deviceModel",
        "device_model", "modelCode", "model_code",
    )
    marketing_keys = (
        "name", "modelBrandName", "model_brand_name", "device", "deviceName",
        "marketingName", "marketing_name", "productName", "product_name",
    )
    for payload in _imei_payload_candidates(data):
        brand = _imei_payload_value(payload, brand_keys)
        technical_model = _imei_payload_value(payload, model_keys)
        marketing_name = _imei_payload_value(payload, marketing_keys)

        # Several IMEI providers return only one combined field named
        # modelBrandName. Without splitting it, the old implementation left
        # brand empty and incorrectly rejected an otherwise valid API result.
        combined = marketing_name or technical_model
        if not brand and combined:
            inferred_brand, inferred_model = _split_combined_device_label(combined)
            brand = inferred_brand
            if inferred_model and inferred_model != combined:
                technical_model = technical_model or inferred_model
                marketing_name = inferred_model

        if brand and not technical_model and marketing_name:
            technical_model = marketing_name
        if brand and technical_model:
            technical_model = decorate_model_with_alias(brand, technical_model)
            marketing_name = normalize_catalog_model_name(marketing_name or technical_model, brand)
            return {
                "brand": brand.strip(),
                "model": marketing_name or technical_model,
                "technical_model": technical_model,
                "marketing_name": marketing_name or technical_model,
            }
    return None

def _is_alpha_public_captcha_url(url):
    lowered = str(url or "").casefold()
    return (
        "alpha.imeicheck.com/api/modelbrandname" in lowered
        and "free_with_key" not in lowered
        and "key=" not in lowered
    )

def _imei_provider_runtime_config():
    token = (getattr(settings, "IMEI_TAC_LOOKUP_TOKEN", "") or "").strip()
    configured = (getattr(settings, "IMEI_TAC_LOOKUP_URL", "") or "").strip()
    configured_urls = list(getattr(settings, "IMEI_TAC_LOOKUP_URLS", ()) or ())
    if configured and configured not in configured_urls:
        configured_urls.insert(0, configured)
    timeout = max(1, int(getattr(settings, "IMEI_TAC_LOOKUP_TIMEOUT", 4) or 4))
    source = "environment" if token or configured_urls else "none"
    try:
        with public_schema_context():
            database_setting = PlatformImeiProviderSetting.objects.filter(pk=1, is_enabled=True).first()
        if database_setting:
            source = "superadmin"
            if not token:
                token = (database_setting.api_key or "").strip()
            endpoint = (database_setting.endpoint_url or "").strip()
            if endpoint and endpoint not in configured_urls:
                configured_urls.insert(0, endpoint)
            timeout = max(2, min(20, int(database_setting.timeout_seconds or timeout)))
    except Exception:
        logger.exception("Unable to load the superadmin IMEI provider setting")
    return {
        "token": token,
        "urls": configured_urls,
        "timeout": timeout,
        "source": source,
    }

def _imei_provider_templates(token, configured_urls=None):
    """Return unattended-safe provider URLs and a configuration diagnosis."""
    if configured_urls is None:
        configured = (getattr(settings, "IMEI_TAC_LOOKUP_URL", "") or "").strip()
        configured_urls = list(getattr(settings, "IMEI_TAC_LOOKUP_URLS", ()) or ())
        if configured and configured not in configured_urls:
            configured_urls.insert(0, configured)
    else:
        configured_urls = list(configured_urls)

    allow_public = bool(getattr(settings, "IMEI_TAC_ALLOW_PUBLIC_CAPTCHA_ENDPOINT", False))
    templates = []
    skipped_public_captcha = False
    missing_token_endpoint = False
    for configured_url in configured_urls:
        configured_url = str(configured_url or "").strip()
        if not configured_url:
            continue
        if "{token}" in configured_url and not token:
            missing_token_endpoint = True
            continue
        if _is_alpha_public_captcha_url(configured_url) and not allow_public:
            skipped_public_captcha = True
            continue
        templates.append(configured_url)

    # Official free server-to-server access uses a personal key. Put this
    # endpoint first so an old public URL left in .env cannot cause a CAPTCHA
    # page to delay or break the auction wizard.
    if token:
        templates.insert(
            0,
            "https://alpha.imeicheck.com/api/free_with_key/modelBrandName?key={token}&imei={imei}&format=json",
        )

    unique = []
    seen = set()
    for value in templates:
        if value not in seen:
            seen.add(value)
            unique.append(value)

    if unique:
        status = "configured"
        message = "سرویس آنلاین IMEI تنظیم شده است."
    elif (skipped_public_captcha or missing_token_endpoint) and not token:
        status = "key_required"
        message = "سرویس عمومی IMEI برای درخواست سرور نیازمند کلید اختصاصی است."
    else:
        status = "not_configured"
        message = "هیچ سرویس آنلاین IMEI قابل‌استفاده‌ای تنظیم نشده است."
    return unique, {"status": status, "message": message, "attempted": 0, "providers": len(unique)}

def lookup_tac_external(imei_or_tac, *, with_diagnostics=False):
    """Resolve an IMEI using unattended-safe providers with bounded retries.

    Public endpoints protected by browser CAPTCHA are skipped by default.
    Callers may request diagnostics without duplicating the provider logic.
    """
    identifier = only_digits(imei_or_tac)
    diagnostics = {"status": "invalid_imei", "message": "IMEI معتبر نیست.", "attempted": 0, "providers": 0}
    if len(identifier) != 15:
        return (None, diagnostics) if with_diagnostics else None

    tac = identifier[:8]
    runtime_config = _imei_provider_runtime_config()
    token = runtime_config["token"]
    templates, diagnostics = _imei_provider_templates(token, runtime_config["urls"])
    diagnostics["configuration_source"] = runtime_config["source"]
    if not templates:
        return (None, diagnostics) if with_diagnostics else None

    attempts = max(1, int(getattr(settings, "IMEI_TAC_LOOKUP_ATTEMPTS", 3) or 3))
    backoff = max(0.1, float(getattr(settings, "IMEI_TAC_BACKOFF_BASE_SECONDS", 0.35) or 0.35))
    timeout = runtime_config["timeout"]
    total_timeout = max(3.0, float(getattr(settings, "IMEI_TAC_TOTAL_TIMEOUT_SECONDS", 10) or 10))
    started_at = time.monotonic()
    last_status = "no_match"
    last_message = "سرویس آنلاین نتیجه قابل‌اعتمادی برنگرداند."

    for attempt in range(1, attempts + 1):
        if time.monotonic() - started_at >= total_timeout:
            last_status = "timeout"
            last_message = "زمان کل پاسخ سرویس آنلاین IMEI به پایان رسید."
            break
        transient_failure = False
        seen = set()
        for url_template in templates:
            try:
                url = url_template.format(imei=identifier, tac=tac, token=token)
            except Exception:
                url = url_template
            if not url or url in seen:
                continue
            seen.add(url)
            diagnostics["attempted"] += 1
            headers = {
                "Accept": "application/json,text/plain;q=0.8",
                "User-Agent": "IranFixit/20.25.14 (+server-side-imei-flow)",
            }
            if token and "{token}" not in url_template and "key=" not in url_template.lower():
                header_name = (getattr(settings, "IMEI_TAC_LOOKUP_AUTH_HEADER", "Authorization") or "Authorization").strip()
                scheme = (getattr(settings, "IMEI_TAC_LOOKUP_AUTH_SCHEME", "Bearer") or "").strip()
                headers[header_name] = f"{scheme} {token}".strip()
            try:
                remaining = total_timeout - (time.monotonic() - started_at)
                if remaining <= 0:
                    last_status = "timeout"
                    break
                request_timeout = max(1, min(timeout, int(remaining)))
                with urlopen(Request(url, headers=headers), timeout=request_timeout) as resp:
                    content_type = (resp.headers.get("Content-Type") or "").lower()
                    body = resp.read(262144).decode("utf-8", "ignore").strip()
                lowered_body = body.casefold()
                if (
                    body.startswith("<")
                    or "cf-chl-" in lowered_body
                    or "cloudflare" in lowered_body
                    or "captcha" in lowered_body
                ):
                    last_status = "captcha_challenge"
                    last_message = "سرویس آنلاین به‌جای API، صفحه کپچا برگرداند؛ کلید اختصاصی Provider لازم است."
                    continue
                try:
                    data = _json.loads(body)
                except ValueError:
                    data = body
            except HTTPError as exc:
                if exc.code in {401, 403}:
                    last_status = "auth_required"
                    last_message = "کلید یا دسترسی سرویس آنلاین IMEI معتبر نیست."
                elif exc.code == 429:
                    last_status = "rate_limited"
                    last_message = "سقف درخواست سرویس آنلاین IMEI پر شده است."
                    transient_failure = True
                elif exc.code >= 500:
                    last_status = "provider_error"
                    last_message = "سرویس آنلاین IMEI موقتاً خطای سرور برگرداند."
                    transient_failure = True
                else:
                    last_status = "http_error"
                    last_message = f"سرویس آنلاین IMEI پاسخ HTTP {exc.code} برگرداند."
                continue
            except (URLError, TimeoutError, OSError):
                last_status = "network_error"
                last_message = "ارتباط خروجی سرور با سرویس آنلاین IMEI برقرار نشد."
                transient_failure = True
                continue

            identity = _extract_imei_identity(data)
            if not identity:
                last_status = "invalid_response"
                last_message = "پاسخ سرویس آنلاین فاقد برند و مدل قابل‌اعتماد بود."
                continue
            result = {
                "brand": identity["brand"],
                "model": identity["model"],
                "technical_model": identity["technical_model"],
                "marketing_name": identity["marketing_name"],
                "source": "external",
                "marketing_alias": identity["marketing_name"] or marketing_alias_for_model(identity["brand"], identity["technical_model"]),
                "lookup_attempts": attempt,
            }
            diagnostics.update({
                "status": "success",
                "message": "برند و مدل از سرویس آنلاین شناسایی شد.",
                "attempt": attempt,
            })
            return (result, diagnostics) if with_diagnostics else result

        if attempt < attempts and transient_failure:
            delay = backoff * (2 ** (attempt - 1))
            if time.monotonic() - started_at + delay >= total_timeout:
                last_status = "timeout"
                last_message = "زمان کل پاسخ سرویس آنلاین IMEI به پایان رسید."
                break
            time.sleep(delay)
            continue
        if not transient_failure:
            break

    diagnostics.update({"status": last_status, "message": last_message})
    return (None, diagnostics) if with_diagnostics else None

def optional_national_code(value):
    value = only_digits(value)
    return value

def is_valid_optional_national_code(value):
    return not value or bool(re.fullmatch(r"\d{10}", value))

def is_valid_iranian_national_code(value):
    code = only_digits(value)
    if not re.fullmatch(r"\d{10}", code or ""):
        return False
    if len(set(code)) == 1:
        return False
    check = int(code[9])
    total = sum(int(code[i]) * (10 - i) for i in range(9))
    remainder = total % 11
    return check == remainder if remainder < 2 else check == 11 - remainder

def is_numeric_text(value):
    value = normalize_digits(value).strip()
    return not value or value.isdigit()

def normalize_phone(value):
    return only_digits(value)

def normalize_money(value):
    cleaned = re.sub(r"[^\d.]", "", normalize_digits(value))
    if not cleaned:
        return Decimal("0")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return Decimal("0")

def normalize_signed_money(value):
    normalized = normalize_digits(value).strip()
    sign = "-" if normalized.startswith("-") else ""
    cleaned = re.sub(r"[^\d.]", "", normalized)
    if not cleaned:
        return Decimal("0")
    try:
        return Decimal(f"{sign}{cleaned}")
    except InvalidOperation:
        return Decimal("0")

def normalize_stock_quantity(value):
    amount = normalize_money(value)
    if amount <= 0:
        return Decimal("0")
    return Decimal(int(amount))

def positive_money(value):
    amount = normalize_money(value)
    return amount if amount > 0 else Decimal("0")

def positive_int(value, default=1):
    digits = only_digits(value)
    if not digits:
        return default
    return max(int(digits), 1)

def safe_money(value):
    return value or Decimal("0")

def max_zero(value):
    return value if value > 0 else Decimal("0")

def money_display(value):
    try:
        return f"{int(value):,}".translate(EN_TO_PERSIAN_DIGITS)
    except (TypeError, ValueError):
        return "۰"

def status_label(status):
    labels = {
        "received": "پذیرش اولیه",
        "waiting_coordination": "منتظر هماهنگی",
        "waiting_part": "منتظر قطعه",
        "checking": "در حال بررسی",
        "repairing": "در حال تعمیر",
        "outsourced": "واسپاری",
        "done": "آماده تحویل",
        "returned": "مرجوعی",
        "delivered": "تحویل شده",
    }
    return labels.get(status, status or "-")

def public_tracking_status_label(repair):
    if repair.status == "done":
        if repair.repair_result == "success":
            return "تعمیر موفق، آماده تحویل"
        if repair.repair_result in {"failed", "no_action"}:
            return "تعمیر ناموفق، آماده تحویل"
    if repair.status == "delivered":
        if repair.repair_result == "success":
            return "تعمیر موفق، تحویل شده"
        if repair.repair_result in {"failed", "no_action"}:
            return "تعمیر ناموفق، تحویل شده"
    return status_label(repair.status)

def compact_address(map_address="", detail=""):
    def clean_part(value):
        value = normalize_digits(value or "").strip()
        value = re.sub(r"\([^)]*\)", "", value)
        value = value.replace("میدانگاه آقا", "").replace("میدانگاه آقا ", "")
        value = re.sub(r"\s+", " ", value).strip(" ،,-")
        return value
    map_address = clean_part(map_address)
    detail = clean_part(detail)
    parts = []
    for p in [map_address, detail]:
        if p and not any(p == x or p in x or x in p for x in parts):
            parts.append(p)
    return "، ".join(parts)

def workshop_courier_policy(workshop):
    policy = getattr(workshop, "courier_fee_policy", "customer") or "customer"
    valid = {choice[0] for choice in WorkshopProfile.COURIER_FEE_POLICY}
    return policy if policy in valid else "customer"

def repair_problem_money(repair, label):
    prefix = f"{label}:"
    for line in (repair.problem or "").splitlines():
        if line.startswith(prefix):
            return normalize_money(line.split(":", 1)[-1])
    return Decimal("0")

def customer_family_name(customer):
    parts = (customer.name or "").split()
    if len(parts) > 1:
        return " ".join(parts[1:])
    return parts[0] if parts else customer.name

def invoice_amounts(invoice, repair=None, posted_discount=None):
    if not invoice:
        return {
            "total": Decimal("0"),
            "discount": Decimal("0"),
            "deposit": Decimal("0"),
            "paid": Decimal("0"),
            "credit": Decimal("0"),
            "payable": Decimal("0"),
        }
    if repair and repair.repair_result in {"failed", "no_action"}:
        return {
            "total": Decimal("0"),
            "discount": Decimal("0"),
            "deposit": safe_money(getattr(invoice, "deposit_amount", Decimal("0"))),
            "paid": safe_money(getattr(invoice, "paid_amount", Decimal("0"))),
            "credit": safe_money(getattr(invoice, "credit_amount", Decimal("0"))),
            "payable": Decimal("0"),
        }
    total = safe_money(invoice.total_cost)
    discount = posted_discount if posted_discount is not None else safe_money(getattr(invoice, "discount_amount", Decimal("0")))
    deposit = safe_money(getattr(invoice, "deposit_amount", Decimal("0")))
    if repair and deposit == 0:
        deposit = repair_problem_money(repair, "مبلغ بیعانه")
    paid = safe_money(getattr(invoice, "paid_amount", Decimal("0")))
    credit = safe_money(getattr(invoice, "credit_amount", Decimal("0")))
    if invoice.is_paid:
        payable = Decimal("0")
    else:
        payable = max_zero(total - discount - deposit - paid)
    return {
        "total": total,
        "discount": discount,
        "deposit": deposit,
        "paid": paid,
        "credit": credit,
        "payable": payable,
    }

def customer_debt_amount(customer):
    # A one-time reviewed (ledger-only) party balance is the accounting source
    # of truth. Its historical invoices remain visible, but must not be added
    # back after a receipt has settled the party account.
    authoritative_balance = customer_authoritative_party_balance(customer)
    if authoritative_balance is not None:
        return max_zero(authoritative_balance)

    # Ordinary parties can have a short gap between delivery and their balance
    # snapshot update. Keep the live invoice fallback for those parties only.
    from django.db.models import DecimalField
    from django.db.models.functions import Coalesce, Greatest

    money = DecimalField(max_digits=20, decimal_places=2)
    zero = Value(Decimal("0"), output_field=money)
    outstanding = Greatest(
        F("total_cost") - F("discount_amount") - F("deposit_amount") - F("paid_amount"),
        zero,
        output_field=money,
    )
    debt = live_financial_invoices(getattr(customer, "organization_id", None)).filter(
        repair__device__customer=customer,
        is_paid=False,
    ).aggregate(total=Coalesce(Sum(outstanding), zero))["total"]
    ledger = customer_account_ledger(customer)
    return max_zero(debt + ledger["debt"] - ledger["credit"])


def legacy_financial_invoice_ids(organization_id):
    """Mapped imported invoices are historical records, not live finance."""
    if not organization_id:
        return []
    from .legacy_import_models import LegacyImportMapping

    return [
        int(target_pk)
        for target_pk in LegacyImportMapping.objects.filter(
            organization_id=organization_id,
            entity_type="invoice",
            target_app="billing",
            target_model__iexact="invoice",
        ).values_list("target_pk", flat=True)
        if str(target_pk).isdigit()
    ]


def live_financial_invoices(organization_id):
    """Exclude target-workshop work-order invoices from end-customer debt.

    Outsourced service receivables are recorded in the inter-workshop ledger.
    Counting the operational target invoice as well would duplicate that debt.
    """
    invoices = Invoice.objects.exclude(pk__in=legacy_financial_invoice_ids(organization_id))
    if organization_id:
        from saas.models import WorkshopOutsourceJob
        from saas.services import public_schema_context

        with public_schema_context():
            outsourced_repair_ids = list(
                WorkshopOutsourceJob.objects.filter(
                    target_organization_id=organization_id,
                    target_repair_id__isnull=False,
                ).exclude(status="cancelled").values_list("target_repair_id", flat=True)
            )
        if outsourced_repair_ids:
            invoices = invoices.exclude(repair_id__in=outsourced_repair_ids)
    return invoices

def account_party_for_phone_role(phone, role="customer", *, allow_fallback=True):
    """Resolve the correct sub-ledger when one phone owns multiple roles.

    Legacy imports deliberately preserve customer and technician accounts as
    separate AccountParty rows. Selecting simply ``order_by(id).first()`` can
    attach receipts and balances to the wrong role.
    """
    phone = normalize_phone(phone)
    if not phone:
        return None
    # Exclude cross-workshop subledgers from ordinary customer/colleague routing.
    # They remain available through their explicit organization link for outsourcing.
    qs = AccountParty.objects.filter(phone=phone, external_organization_id__isnull=True)
    role_preferences = {
        "customer": ("customer", "colleague"),
        "technician": ("internal_seller", "colleague"),
        "supplier": ("internal_seller", "company"),
        "colleague": ("colleague", "customer"),
    }
    for kind in role_preferences.get(role, (role,)):
        # Prefer an imported role-specific sub-ledger when present.
        party = qs.filter(kind=kind, ledger_only=True).order_by("id").first()
        if party:
            return party
        party = qs.filter(kind=kind).order_by("id").first()
        if party:
            return party
    return qs.order_by("id").first() if allow_fallback else None


def customer_account_party(customer):
    if not customer or not customer.phone:
        return None
    return account_party_for_phone_role(customer.phone, "customer")


def customer_authoritative_party_balance(customer):
    """Return a reviewed party balance, or ``None`` when invoices are live.

    Imported/reviewed people use ``ledger_only`` specifically so old invoice
    history never changes current accounting. All customer-facing summaries
    must use this same decision point.
    """
    party = customer_account_party(customer)
    if not party or not getattr(party, "ledger_only", False):
        return None
    if not getattr(party, "balance_is_initialized", False):
        return None
    if getattr(party, "external_organization_id", None):
        return None
    return safe_money(getattr(party, "current_balance", Decimal("0")))

def customer_account_ledger(customer):
    """Manual account balance for money that is not part of a specific invoice.

    Positive debt means the customer/colleague owes the workshop.
    Positive credit means the workshop owes the customer/colleague, e.g. colleague overpayment.
    """
    party = customer_account_party(customer)
    debt = Decimal("0")
    credit = Decimal("0")
    if not party:
        return {"debt": debt, "credit": credit, "balance": debt - credit}

    if getattr(party, "ledger_only", False) and getattr(party, "balance_is_initialized", False):
        balance = safe_money(getattr(party, "current_balance", Decimal("0")))
        return {
            "debt": max_zero(balance),
            "credit": max_zero(-balance),
            "balance": balance,
        }

    opening = safe_money(getattr(party, "opening_balance", Decimal("0")))
    if opening > 0:
        debt += opening
    elif opening < 0:
        credit += abs(opening)

    from django.db.models import Case, DecimalField, When
    from django.db.models.functions import Coalesce

    money = DecimalField(max_digits=20, decimal_places=2)
    zero = Value(Decimal("0"), output_field=money)
    totals = FinancialTransaction.objects.filter(
        party=party,
        invoice__isnull=True,
    ).aggregate(
        debit=Coalesce(
            Sum(Case(
                When(kind__in={"party_debt", "sale", "payment", "expense", "petty_out"}, then=F("amount")),
                default=zero,
                output_field=money,
            )),
            zero,
        ),
        credit=Coalesce(
            Sum(Case(
                When(kind__in={"receipt", "purchase"}, then=F("amount")),
                default=zero,
                output_field=money,
            )),
            zero,
        ),
    )
    debt += totals["debit"]
    credit += totals["credit"]
    return {"debt": debt, "credit": credit, "balance": debt - credit}

def record_colleague_overpayment(
    repair,
    invoice,
    payment_parts,
    *,
    card_reader=None,
    transfer_bank=None,
    cash_box=None,
):
    """Record only the real excess settlement, preserving its actual method.

    The invoice itself is capped at the amount due. Any extra amount from a
    colleague becomes a separate party credit, but must still land in the same
    bank/card-reader/cash-box that actually received the money.
    """
    customer = repair.device.customer
    party = account_party_for_customer(customer)
    labels = {"cash": "نقدی", "transfer": "کارت به کارت", "card": "کارت‌خوان", "courier": "تسویه از پیک"}
    method_map = {"courier": "cash"}
    created = []
    settlement_group = uuid.uuid4()
    for method in ["cash", "transfer", "card", "courier"]:
        amount = safe_money(payment_parts.get(method, Decimal("0")))
        if amount <= 0:
            continue
        bank = transfer_bank if method == "transfer" else (card_reader.bank if method == "card" and card_reader else None)
        reader = card_reader if method == "card" else None
        box = cash_box if method in {"cash", "courier"} else None
        created.append(FinancialTransaction.objects.create(
            kind="receipt",
            amount=amount,
            method=method_map.get(method, method),
            party=party,
            invoice=None,
            bank=bank,
            card_reader=reader,
            cash_box=box,
            description=f"اضافه‌پرداخت همکار بابت قبض {repair.code} - {labels.get(method, method)} - فاکتور {invoice.id if invoice else '-'}",
            settlement_group=settlement_group,
            document_date=format_jalali_date(timezone.localtime(timezone.now())),
        ))
    return created

def settle_failed_repair_invoice(repair):
    """Close a failed repair without inventing a refund transaction.

    Existing deposit/receipt amounts become a negative invoice balance (credit
    owed to the customer). The actual refund must be posted later using its real
    cash-box/bank/method from accounting.
    """
    invoice = Invoice.objects.filter(repair=repair).first()
    if not invoice:
        return Decimal("0")
    collected = safe_money(invoice.deposit_amount) + safe_money(invoice.paid_amount)
    invoice.total_cost = Decimal("0")
    invoice.discount_amount = Decimal("0")
    invoice.credit_amount = Decimal("0")
    invoice.is_paid = True
    if not invoice.paid_at:
        invoice.paid_at = timezone.now()
    invoice.save(update_fields=["total_cost", "discount_amount", "credit_amount", "is_paid", "paid_at"])
    if collected > 0:
        log_internal_notification_once(
            repair,
            "customer_paid",
            f"پرونده ناموفق شد؛ مبلغ {money_display(collected)} تومان به عنوان بستانکاری/وجه قابل استرداد مشتری باقی ماند. خروج واقعی وجه را از حسابداری با روش واقعی ثبت کنید.",
            reverse("repairs:customer_review", kwargs={"code": normalize_digits(repair.code)}),
        )
    return collected

def cap_payment_parts_for_invoice(payment_parts, cap_amount):
    remaining = safe_money(cap_amount)
    capped = {}
    # Keep the user's real order of settlement methods stable and never attach more than the invoice needs.
    for method in ["cash", "transfer", "card", "courier", "check"]:
        amount = safe_money(payment_parts.get(method, Decimal("0")))
        use = min(amount, remaining)
        capped[method] = use
        remaining -= use
        if remaining <= 0:
            remaining = Decimal("0")
    return capped

def last_payment_date_for_invoice(invoice, repair=None):
    if not invoice:
        return "-"
    payment = FinancialTransaction.objects.filter(invoice=invoice, kind="receipt").order_by("-transaction_date", "-id").first()
    if payment:
        return format_jalali_date(payment.transaction_date)
    if invoice.paid_at:
        return format_jalali_date(invoice.paid_at)
    amounts = invoice_amounts(invoice, repair)
    if amounts["deposit"] > 0 and repair:
        return format_jalali_date(repair.created_at)
    return "-"

def account_party_for_customer(customer):
    phone = normalize_phone(customer.phone)
    person = PersonProfile.objects.filter(phone=phone).exclude(kind="customer").order_by("id").first() if phone else None
    has_technician_role = Technician.objects.filter(phone=phone).exists() if phone else False
    if has_technician_role or (person and person.kind in {"owner", "manager", "reception", "accountant", "technician", "courier"}):
        preferred_kind = "colleague"
    elif person and person.kind in {"internal_seller", "company"}:
        preferred_kind = "internal_seller"
    elif customer.is_colleague or (person and person.kind == "colleague"):
        preferred_kind = "colleague"
    else:
        preferred_kind = "customer"
    party = customer_account_party(customer)
    if party is None:
        party = AccountParty.objects.create(
            name=customer.name or "مشتری",
            phone=customer.phone or "",
            kind=preferred_kind,
            credit_limit=customer.credit_limit,
            credit_score=customer.credit_score,
            debt_reminder_enabled=customer.debt_reminder_enabled,
            debt_reminder_interval_days=customer.debt_reminder_interval_days,
        )
    changed = False
    if customer.name and party.name != customer.name:
        party.name = customer.name
        changed = True
    if customer.phone and party.phone != customer.phone:
        party.phone = customer.phone
        changed = True
    if not party.ledger_only and party.kind != preferred_kind:
        party.kind = preferred_kind
        changed = True
    if changed:
        party.save(update_fields=["name", "phone", "kind"])
    return party

def create_delivery_receipts(
    invoice,
    repair,
    payment_parts,
    check_number="",
    check_due_date="",
    check_owner_name="",
    check_recipient_national_id="",
    check_description="",
    card_reader=None,
    transfer_bank=None,
    cash_box=None,
):
    customer = repair.device.customer
    party = account_party_for_customer(customer)
    labels = {
        "cash": "نقدی",
        "transfer": "کارت به کارت",
        "card": "کارت‌خوان",
        "check": "چک",
        "courier": "تسویه از پیک",
    }
    method_map = {"courier": "cash"}
    settlement_group = uuid.uuid4()
    check_origin_transaction = None
    for method, amount in payment_parts.items():
        if amount <= 0:
            continue
        destination_bank = None
        destination_reader = None
        if method == "card" and card_reader:
            destination_reader = card_reader
            destination_bank = card_reader.bank
        elif method == "transfer":
            destination_bank = transfer_bank
        destination_cash_box = cash_box if method in {"cash", "courier"} else None
        created_tx = FinancialTransaction.objects.create(
            kind="receipt",
            amount=amount,
            method=method_map.get(method, method),
            party=party,
            invoice=invoice,
            bank=destination_bank,
            card_reader=destination_reader,
            cash_box=destination_cash_box,
            description=f"دریافت هنگام تحویل قبض {repair.code} - {labels.get(method, method)}",
            settlement_group=settlement_group,
            document_date=format_jalali_date(timezone.localtime(timezone.now())),
        )
        if method == "check":
            check_origin_transaction = created_tx
    check_amount = payment_parts.get("check", Decimal("0"))
    if check_amount > 0:
        if not check_recipient_national_id:
            check_recipient_national_id = only_digits(WorkshopProfile.current().national_id)
        Check.objects.create(
            number=check_number or f"قبض {repair.code}",
            owner_name=check_owner_name or customer.name,
            amount=check_amount,
            due_date=check_due_date or format_jalali_date(timezone.localtime(timezone.now())),
            recipient_national_id=check_recipient_national_id or "",
            party=party,
            origin_transaction=check_origin_transaction,
            status="received",
            description=check_description or f"چک دریافتی هنگام تحویل قبض {repair.code}",
        )

def split_issue_titles(value):
    titles = []
    for item in re.split(r"[،,\n]+", value or ""):
        title = item.strip()
        if title and title not in titles:
            titles.append(title)
    return titles

def estimate_online_repair_cost(brand="", model="", imei="", issues=None):
    """Return a conservative public cost estimate based on historical repair invoices."""
    brand = (brand or "").strip()
    model = (model or "").strip()
    imei = only_digits(imei or "")
    tac = imei[:8] if len(imei) >= 8 and imei != "000000000000000" else ""
    issues = issues or []
    if issues and (brand or model):
        try:
            from saas.analytics.catalog import resolve_catalog_item
            from saas.analytics.pricing import smart_repair_price_estimate

            canonical_model = resolve_catalog_item(
                "device_model", model, parent_name=brand, technical_name=model
            ).item
            canonical_brand = resolve_catalog_item("device_brand", brand).item if brand else None
            estimates = []
            if canonical_model:
                for issue_title in issues:
                    canonical_issue = resolve_catalog_item("customer_issue", issue_title).item
                    if not canonical_issue:
                        continue
                    estimate = smart_repair_price_estimate(
                        brand=str(canonical_brand.canonical_id) if canonical_brand else None,
                        model=str(canonical_model.canonical_id),
                        issue=str(canonical_issue.canonical_id),
                        minimum_sample=3,
                        customer_type="customer",
                        require_model_issue=True,
                    )
                    if estimate.get("available"):
                        estimates.append((issue_title, estimate))
            if estimates and len(estimates) == len([x for x in issues if x]):
                low = sum((Decimal(x[1].get("min") or 0) for x in estimates), Decimal("0"))
                high = sum((Decimal(x[1].get("max") or 0) for x in estimates), Decimal("0"))
                suggested = sum((Decimal(x[1].get("suggested") or 0) for x in estimates), Decimal("0"))
                weighted_score = int(round(sum(int(x[1].get("confidence_score") or 0) for x in estimates) / len(estimates)))
                confidence = "بالا" if weighted_score >= 75 else ("متوسط" if weighted_score >= 45 else "کم")
                return {
                    "available": True,
                    "min": low,
                    "max": high,
                    "avg": suggested,
                    "median": suggested,
                    "p20": low,
                    "p80": high,
                    "raw_min": low,
                    "raw_max": high,
                    "source": "موتور هوشمند مرکزی: مدل + عیب با حذف داده پرت و تعدیل نمونه کم",
                    "confidence": confidence,
                    "confidence_score": weighted_score,
                    "count": sum(int(x[1].get("count") or 0) for x in estimates),
                    "method": "robust_hierarchical_v2",
                    "per_issue": [
                        {
                            "issue": title,
                            "suggested": item.get("suggested"),
                            "min": item.get("min"),
                            "max": item.get("max"),
                            "confidence_score": item.get("confidence_score", 0),
                        }
                        for title, item in estimates
                    ],
                }
        except Exception:
            logger.exception("Canonical online repair estimate failed; using tenant fallback")
    base = Invoice.all_objects.filter(
        total_cost__gt=0, repair__device__customer__is_colleague=False
    ).select_related("repair", "repair__device", "repair__device__customer")

    def qs_any_issue(qs):
        if not issues:
            return qs
        condition = Q()
        for issue in issues:
            if issue:
                condition |= Q(repair__problem__icontains=issue)
        return qs.filter(condition) if condition else qs

    candidates = []
    if model and issues:
        candidates.append(("سوابق همین مدل و عیب", qs_any_issue(base.filter(repair__device__model__iexact=model))))

    chosen_label = ""
    chosen_qs = None
    for label, qs in candidates:
        if qs.exists():
            chosen_label = label
            chosen_qs = qs.order_by("-repair__created_at", "-id")
            break

    if not chosen_qs:
        return {
            "available": False,
            "min": Decimal("0"),
            "max": Decimal("0"),
            "avg": Decimal("0"),
            "source": "بدون سابقه کافی؛ قیمت نهایی با پیشنهاد تعمیرگاه‌ها تعیین می‌شود",
            "confidence": "کم",
            "count": 0,
        }

    amounts = [Decimal(x or 0) for x in chosen_qs.values_list("total_cost", flat=True)[:30] if x and Decimal(x or 0) > 0]
    if not amounts:
        return {"available": False, "min": Decimal("0"), "max": Decimal("0"), "avg": Decimal("0"), "source": chosen_label, "confidence": "کم", "count": chosen_qs.count()}
    amounts = sorted(amounts)
    middle = amounts[len(amounts) // 2]
    low = amounts[max(0, int(len(amounts) * 0.20) - 1)] if len(amounts) >= 5 else min(amounts)
    high = amounts[min(len(amounts) - 1, int(len(amounts) * 0.80))] if len(amounts) >= 5 else max(amounts)
    count = chosen_qs.count()
    confidence = "بالا" if count >= 5 and (brand or model) and issues else ("متوسط" if count >= 3 else "کم")
    return {"available": True, "min": low, "max": high, "avg": middle, "source": chosen_label, "confidence": confidence, "count": count}

def attach_customer_user_to_lead(phone):
    phone = normalize_phone(phone)
    if not phone:
        return None
    profile = AccountProfile.objects.select_related("user").filter(phone=phone, public_role="individual", status="active").first()
    return profile.user if profile else None

def link_online_leads_to_user(phone, user):
    """Attach every online request with this mobile to the newly-created individual account."""
    phone = normalize_phone(phone)
    if not phone or not user:
        return 0
    updated = 0
    if getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        try:
            from django_tenants.utils import schema_context
            with public_schema_context():
                schemas = list(Organization.objects.filter(status__in=["trial", "active"]).values_list("schema_name", flat=True))
            for schema_name in schemas:
                if not schema_name:
                    continue
                try:
                    with schema_context(schema_name):
                        updated += OnlineRepairLead.all_objects.filter(
                            phone=phone, customer_user__isnull=True
                        ).update(customer_user=user, updated_at=timezone.now())
                except Exception:
                    logger.exception("Could not link online leads in tenant", extra={"schema_name": schema_name, "user_id": user.pk})
            return updated
        except Exception:
            logger.exception("Could not enumerate tenants for online lead linking", extra={"user_id": user.pk})
    try:
        return OnlineRepairLead.all_objects.filter(
            phone=phone, customer_user__isnull=True
        ).update(customer_user=user, updated_at=timezone.now())
    except Exception:
        logger.exception("Could not link online leads in current schema", extra={"user_id": user.pk})
        return updated

def publish_online_lead_for_workshops(lead):
    first_publish = not lead.published_at
    if first_publish:
        lead.published_at = timezone.now()
    lead.status = "proposal_open"
    # Customer SMS is optional per workshop offer; no automatic delayed SMS is scheduled.
    lead.first_customer_notify_at = None
    lead.save(update_fields=["status", "published_at", "first_customer_notify_at", "updated_at"])
    if first_publish:
        try:
            with public_schema_context():
                workshop_ids = list(
                    Organization.objects.filter(
                        organization_type=Organization.TYPE_WORKSHOP,
                        status__in=["trial", "active"],
                    ).values_list("id", flat=True)
                )
            publish(
                [organization_group(org_id) for org_id in workshop_ids],
                title="درخواست تعمیر آنلاین جدید",
                message=f"{lead.device_brand} {lead.device_model} در {lead.city or lead.province or 'محدوده نامشخص'} برای قیمت‌دهی سه‌روزه منتشر شد.",
                level="info",
                link="/repairs/online/?status=repair_market",
                event="online_repair_lead",
            )
        except Exception:
            logger.exception("Could not broadcast online repair lead", extra={"lead_id": lead.pk})
    if not lead.tracking_notified_at:
        try:
            setting = SmsProviderSetting.current()
            tracking_path = f"/er/{lead.tracking_code}"
            tracking_url = f"iranfixit.ir{tracking_path}"
            rendered_sms = render_configured_sms(
                "online_repair_registered",
                {
                    "customer_name": lead.customer_name,
                    "phone": lead.phone,
                    "device": f"{lead.device_brand} {lead.device_marketing_name or lead.device_model}".strip(),
                    "est_code": lead.tracking_code,
                    "online_link": tracking_url,
                    "short_link": tracking_url,
                },
                fallback_body="درخواست ثبت شد. پیگیری: iranfixit.ir/er/%est_code%",
            )
            result = send_sms(
                setting,
                lead.phone,
                rendered_sms.body,
                pattern_code=rendered_sms.pattern_code,
                pattern_params=rendered_sms.pattern_params,
                refresh_balance=False,
                organization=getattr(lead, "organization", None),
            )
            if result.success:
                lead.tracking_notified_at = timezone.now()
                lead.save(update_fields=["tracking_notified_at", "updated_at"])
        except Exception:
            logger.exception("Could not send online repair registration SMS", extra={"lead_id": lead.pk})
    return lead

def quality_to_issue_quality(value):
    mapping = {"original": "original", "high_copy": "high_copy", "copy": "copy", "used": "used", "other": "none"}
    return mapping.get(value or "", "none")

def apply_inventory_part_usage(item, new_part_id, new_qty, repair, note="مصرف قطعه در تعمیر"):
    """Sync one repair issue with inventory without double-decrementing stock on repeated saves."""
    old_part = item.inventory_part
    old_qty = item.inventory_quantity or Decimal("0")
    new_qty = new_qty or Decimal("0")
    new_part = InventoryPart.objects.filter(id=new_part_id, is_active=True).first() if new_part_id else None

    if old_part and (not new_part or old_part.id != new_part.id):
        old_part.quantity = (old_part.quantity or Decimal("0")) + old_qty
        old_part.save(update_fields=["quantity", "updated_at"])
        InventoryMovement.objects.create(part=old_part, repair=repair, kind="return", quantity=old_qty, unit_price=old_part.avg_buy_price, note="برگشت خودکار به دلیل تغییر قطعه در فرم تعمیر")

    if new_part:
        if old_part and old_part.id == new_part.id:
            delta = new_qty - old_qty
            if delta > 0:
                new_part.quantity = max_zero((new_part.quantity or Decimal("0")) - delta)
                new_part.save(update_fields=["quantity", "updated_at"])
                InventoryMovement.objects.create(part=new_part, repair=repair, kind="use", quantity=delta, unit_price=new_part.avg_buy_price, note=note)
            elif delta < 0:
                back = abs(delta)
                new_part.quantity = (new_part.quantity or Decimal("0")) + back
                new_part.save(update_fields=["quantity", "updated_at"])
                InventoryMovement.objects.create(part=new_part, repair=repair, kind="return", quantity=back, unit_price=new_part.avg_buy_price, note="برگشت مقدار اضافه قطعه")
        else:
            new_part.quantity = max_zero((new_part.quantity or Decimal("0")) - new_qty)
            new_part.save(update_fields=["quantity", "updated_at"])
            InventoryMovement.objects.create(part=new_part, repair=repair, kind="use", quantity=new_qty, unit_price=new_part.avg_buy_price, note=note)
    return new_part

def ensure_repair_issue_costs(repair):
    if repair.issue_costs.exists():
        return
    issue_line = ""
    for line in repair.problem.splitlines():
        if line.startswith("عیب اعلام شده:"):
            issue_line = line.split(":", 1)[-1].strip()
            break
    for title in split_issue_titles(issue_line or repair.problem.splitlines()[0] if repair.problem else ""):
        RepairIssueCost.objects.get_or_create(repair=repair, title=title)

def sync_repair_invoice_total(repair):
    total = Decimal("0")
    for item in repair.issue_costs.all():
        total += item.repair_cost
    Invoice.objects.update_or_create(
        repair=repair,
        defaults={"total_cost": total},
    )
    return total

def customer_review_path(repair):
    """Return the canonical relative customer-tracking route for a repair."""
    code = normalize_digits(repair.code)
    return normalize_digits(reverse("short_repair_status", kwargs={"code": code}))


def customer_review_url(request, repair):
    # لینک‌های قابل کپی باید همیشه با اعداد انگلیسی ساخته شوند؛
    # نمایش فارسی عدد فقط برای متن UI است، نه URL.
    code = normalize_digits(repair.code)
    path = reverse("short_repair_status", kwargs={"code": code})
    # SMS links must stay short.  Cache the routing metadata server-side; the
    # public resolver can use it without exposing a signed routing token in
    # every message.  Cache failure is deliberately non-blocking because the
    # resolver still supports the legacy lookup fallback.
    schema_name = getattr(connection, "schema_name", "") or ""
    if schema_name and repair.id and repair.organization_id:
        cache_key = "iranfixit:public-repair-route:" + hashlib.sha256(code.encode("utf-8")).hexdigest()
        try:
            cache.set(
                cache_key,
                {
                    "code": code,
                    "repair_id": repair.id,
                    "organization_id": repair.organization_id,
                    "schema_name": schema_name,
                },
                timeout=60 * 60 * 24,
            )
        except Exception:
            pass
    public_domain = (getattr(settings, "PUBLIC_DOMAIN", "") or "").strip()
    if public_domain:
        return normalize_digits(f"https://{public_domain}{path}")
    if request is None:
        return normalize_digits(path)
    return normalize_digits(request.build_absolute_uri(path))

def repair_problem_meta(repair):
    meta = {}
    for line in (repair.problem or "").splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip()] = value.strip()
    return meta

def vcf_escape(value):
    value = normalize_digits(str(value or "")).strip()
    return value.replace("\\", "\\\\").replace(";", r"\;").replace(",", r"\,").replace("\n", r"\n").replace("\r", "")

def eligible_technician_user_ids_for_workshop(organization):
    """Return the owner plus accepted and internal workshop technicians."""
    if not organization:
        return set()
    allowed_user_ids = {
        row["user_id"]
        for row in accepted_technician_membership_rows(organization.id)
    }
    allowed_user_ids.update(
        row["user_id"]
        for row in active_internal_technician_membership_rows(organization.id)
    )
    owner_id = getattr(organization, "owner_id", None)
    if owner_id:
        allowed_user_ids.add(owner_id)
    return allowed_user_ids


def responsible_technicians_for_workshop(organization):
    """Use the owner plus accepted/internal technicians in final repair forms."""
    return active_technicians_for_workshop(organization)


def active_technicians_for_workshop(organization):
    """Return accepted technicians and self-heal missing tenant identities.

    Invitation membership is authoritative in ``public``.  Older releases could
    accept an invitation without creating the matching ``Technician`` row in
    every operational schema, which made the invited username disappear from
    the responsible-technician selector.  Repair that drift before returning
    the list; reconciliation is idempotent.
    """
    if not organization:
        return Technician.all_objects.none()

    invitation_rows = accepted_technician_membership_rows(organization.id)
    internal_rows = active_internal_technician_membership_rows(organization.id)
    membership_rows = [(row, True) for row in invitation_rows] + [(row, False) for row in internal_rows]
    allowed_user_ids = {row["user_id"] for row, _requires_invitation in membership_rows}
    owner_id = getattr(organization, "owner_id", None)
    if owner_id:
        allowed_user_ids.add(owner_id)
    if not allowed_user_ids:
        return Technician.all_objects.none()

    existing_user_ids = set(
        Technician.all_objects.filter(
            organization_id=organization.id,
            user_id__in=allowed_user_ids,
            status="active",
        ).values_list("user_id", flat=True)
    )
    missing_user_ids = allowed_user_ids - existing_user_ids

    # Owner identity and invited memberships have separate reconciliation
    # contracts.  Fail closed: a transient reconciliation error must not add an
    # unverified technician to the selector.
    if owner_id and owner_id in missing_user_ids:
        try:
            reconcile_workshop_owner_technician(organization.id)
        except Exception:
            logger.exception(
                "Workshop owner technician reconciliation failed",
                extra={"organization_id": organization.id, "user_id": owner_id},
            )
    for row, requires_accepted_invitation in membership_rows:
        if row["user_id"] not in missing_user_ids:
            continue
        try:
            reconcile_technician_membership_record(
                row["id"],
                force_active=requires_accepted_invitation,
            )
        except Exception:
            logger.exception(
                "Invited technician reconciliation failed",
                extra={
                    "organization_id": organization.id,
                    "user_id": row["user_id"],
                    "membership_id": row["id"],
                },
            )

    return (
        Technician.all_objects.filter(
            organization_id=organization.id,
            user_id__in=allowed_user_ids,
            status="active",
        )
        .select_related("user", "organization")
        .order_by("name", "username", "id")
    )

def log_repair_notification(repair, kind, recipient, message, link=""):
    return RepairNotification.objects.create(
        repair=repair,
        kind=kind,
        recipient=recipient,
        message=message,
        link=link,
        is_sent=False,
    )

def status_sms_mode(request):
    """Return the explicit SMS mode for a lifecycle transition.

    New forms use a mutually-exclusive three-state selector. The old checkbox
    remains supported for bookmarked/legacy forms.
    """
    if request.method != "POST":
        return "none"
    mode = (request.POST.get("status_sms_mode") or "").strip()
    if mode in {"none", "without_price", "with_price"}:
        return mode
    if request.POST.get("send_status_sms") == "on":
        return "without_price"
    return "none"

def status_sms_requested(request):
    return status_sms_mode(request) != "none"

def status_sms_with_price(request):
    return status_sms_mode(request) == "with_price"

def log_internal_notification_once(repair, kind, message, link=""):
    return RepairNotification.objects.get_or_create(
        repair=repair,
        kind=kind,
        defaults={
            "recipient": "تعمیرگاه",
            "message": message,
            "link": link,
            "is_sent": False,
            "delivery_status": "queued",
        },
    )

def repair_summary_context(request, repair, **extra):
    invoice = Invoice.objects.filter(repair=repair).first()
    context = {
        "repair": repair,
        "invoice": invoice,
        "items": repair.issue_costs.select_related("technician"),
        "online_link": customer_review_url(request, repair),
    }
    context.update(extra)
    return context

def gregorian_to_jalali(gy, gm, gd):
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    if gy > 1600:
        jy = 979
        gy -= 1600
    else:
        jy = 0
        gy -= 621
    gy2 = gy + 1 if gm > 2 else gy
    days = 365 * gy + ((gy2 + 3) // 4) - ((gy2 + 99) // 100) + ((gy2 + 399) // 400) - 80 + gd + g_d_m[gm - 1]
    jy += 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + days // 31
        jd = 1 + days % 31
    else:
        jm = 7 + (days - 186) // 30
        jd = 1 + (days - 186) % 30
    return jy, jm, jd

def format_jalali_date(value):
    if not value:
        return "-"
    jy, jm, jd = gregorian_to_jalali(value.year, value.month, value.day)
    return f"{jy:04d}/{jm:02d}/{jd:02d}".translate(EN_TO_PERSIAN_DIGITS)

def customer_summary(customer):
    repairs = Repair.objects.filter(device__customer=customer)
    unpaid_total = (
        Invoice.objects.filter(repair__device__customer=customer, is_paid=False)
        .aggregate(total=Sum("total_cost"))
        .get("total")
        or Decimal("0")
    )
    last_paid_invoice = (
        Invoice.objects.filter(repair__device__customer=customer, is_paid=True)
        .select_related("repair")
        .order_by("-paid_at", "-id")
        .first()
    )
    last_paid_date = None
    if last_paid_invoice:
        last_paid_date = last_paid_invoice.paid_at or last_paid_invoice.repair.created_at
    return {
        "repair_count": repairs.count(),
        "device_count": Device.objects.filter(customer=customer).count(),
        "active_repairs": repairs.exclude(status__in=["done", "delivered"]).count(),
        "debt": int(unpaid_total),
        "last_payment_date": format_jalali_date(last_paid_date),
    }

def panel_organization_for_feature(user, request=None, organization_type=None):
    target_type = organization_type or Organization.TYPE_WORKSHOP
    organization = getattr(request, "organization", None) if request is not None else None
    if organization and getattr(user, "is_superuser", False):
        return organization
    if organization and getattr(organization, "organization_type", "") == target_type and not getattr(organization, "is_default", False):
        try:
            belongs_to_user = (
                organization.owner_id == getattr(user, "id", None)
                or organization.memberships.filter(user=user, status="active").exists()
            )
            if belongs_to_user:
                return organization
        except Exception:
            pass
    try:
        return business_organization_for_user(user, target_type, create_if_missing=False)
    except Exception:
        return None

def part_sellers_for_workshop(organization):
    if not organization:
        return PartSeller.objects.none()
    return (
        PartSeller.objects.filter(is_active=True, organization_id=organization.id)
        .select_related("user", "organization")
        .distinct()
        .order_by("name")
    )

def jalali_to_gregorian(jy, jm, jd):
    jy = int(jy)
    jm = int(jm)
    jd = int(jd)
    if jy > 979:
        gy = 1600
        jy -= 979
    else:
        gy = 621
    days = 365 * jy + (jy // 33) * 8 + ((jy % 33 + 3) // 4) + 78 + jd
    if jm < 7:
        days += (jm - 1) * 31
    else:
        days += ((jm - 7) * 30) + 186
    gy += 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        gy += 100 * ((days - 1) // 36524)
        days = (days - 1) % 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    sal_a = [0, 31, 29 if (gy % 4 == 0 and gy % 100 != 0) or (gy % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 1
    while gm <= 12 and gd > sal_a[gm]:
        gd -= sal_a[gm]
        gm += 1
    return gy, gm, gd

def parse_iso_date(value):
    value = normalize_digits(value or "").strip()
    if not value:
        return None
    try:
        y, m, d = [int(x) for x in value.split("-")]
        return date(y, m, d)
    except Exception:
        return None

def parse_jalali_date(value):
    value = normalize_digits(value or "").strip().replace("-", "/")
    if not value:
        return None
    try:
        y, m, d = [int(x) for x in value.split("/")]
        gy, gm, gd = jalali_to_gregorian(y, m, d)
        return date(gy, gm, gd)
    except Exception:
        return None

def report_date_filters(request):
    today = timezone.localdate()
    preset = only_digits(request.GET.get("preset"))
    if preset in {"7", "30", "90"}:
        return today - timedelta(days=int(preset)-1), today
    start = parse_jalali_date(request.GET.get("start_jalali")) or parse_iso_date(request.GET.get("start")) or (today - timedelta(days=30))
    end = parse_jalali_date(request.GET.get("end_jalali")) or parse_iso_date(request.GET.get("end")) or today
    if end < start:
        start, end = end, start
    return start, end

__all__ = [name for name in globals() if not name.startswith("__")]
