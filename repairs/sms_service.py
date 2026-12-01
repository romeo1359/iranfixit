from __future__ import annotations

import json
from contextlib import nullcontext
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone


MELIPAYAMAK_SEND_URL = "https://rest.payamak-panel.com/api/SendSMS/SendSMS"
MELIPAYAMAK_CREDIT_URL = "https://rest.payamak-panel.com/api/SendSMS/GetCredit"
MELIPAYAMAK_PATTERN_URL = "https://rest.payamak-panel.com/api/SendSMS/BaseServiceNumber"
MAXSMS_BASE_URL = "https://api.panelchi.com"
MAXSMS_SOURCE_NUMBER = "10001"


def _provider_schema_context(setting):
    """Persist shared-provider health fields in their source schema."""
    schema_name = getattr(setting, "_iranfixit_provider_schema", "")
    current_schema = getattr(connection, "schema_name", "")
    if (
        not schema_name
        or schema_name == current_schema
        or not getattr(settings, "ENABLE_DJANGO_TENANTS", False)
        or connection.vendor != "postgresql"
    ):
        return nullcontext()
    from django_tenants.utils import schema_context
    return schema_context(schema_name)


@dataclass
class SmsResult:
    success: bool
    message_id: str = ""
    error: str = ""
    balance: Decimal | None = None
    balance_unit: str = ""
    raw: Any = None
    dry_run: bool = False
    charged_amount_toman: Decimal = Decimal("0")
    wallet_balance_before_toman: Decimal | None = None
    wallet_balance_after_toman: Decimal | None = None
    provider_cost_toman: Decimal = Decimal("0")
    balance_before: Decimal | None = None


def _decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, TypeError, ValueError):
        return None


def _sms_segment_count(message: str) -> int:
    length = len(str(message or ""))
    if length <= 0:
        return 0
    single_limit = 70 if any(ord(ch) > 127 for ch in message) else 160
    multi_limit = 67 if single_limit == 70 else 153
    if length <= single_limit:
        return 1
    return (length + multi_limit - 1) // multi_limit


def _balance_delta_toman(unit: str, before: Decimal | None, after: Decimal | None) -> Decimal:
    if before is None or after is None or before <= after:
        return Decimal("0")
    delta = before - after
    if unit == "rial":
        return delta / Decimal("10")
    if unit == "toman":
        return delta
    return Decimal("0")


def _estimate_sms_charge_toman(setting, message: str, before: Decimal | None, after: Decimal | None) -> Decimal:
    unit = getattr(setting, "last_credit_unit", "") or ""
    charge = _balance_delta_toman(unit, before, after)
    if charge > 0:
        return charge.quantize(Decimal("1"))
    unit_price = Decimal(getattr(setting, "sms_unit_price_toman", 0) or 0)
    if unit_price <= 0:
        return Decimal("0")
    return (unit_price * _sms_segment_count(message)).quantize(Decimal("1"))


def sms_wallet_charge_toman(setting, message: str) -> Decimal:
    """Return the tenant tariff set by Super Admin times SMS segment count."""
    unit_price = Decimal(getattr(setting, "sms_unit_price_toman", 0) or 0)
    if unit_price <= 0:
        return Decimal("0")
    return (unit_price * _sms_segment_count(message)).quantize(Decimal("1"))


def _charge_organization_sms_wallet(organization, amount_toman: Decimal) -> Decimal:
    _before, deducted, _after = charge_organization_sms_wallet_with_balance(organization, amount_toman)
    return deducted


def charge_organization_sms_wallet_with_balance(organization, amount_toman: Decimal):
    """Atomically debit an organization wallet and return (before, debit, after)."""
    if not organization or amount_toman <= 0:
        return Decimal("0"), Decimal("0"), Decimal("0")
    from saas.models import Organization
    try:
        from django_tenants.utils import schema_context
    except ImportError:  # pragma: no cover - local SQLite mode
        schema_context = None

    def debit():
        with transaction.atomic():
            locked = Organization.objects.select_for_update().get(pk=organization.pk)
            current = Decimal(locked.sms_credit_balance_toman or 0)
            deducted = min(current, amount_toman)
            after = current - deducted
            if deducted:
                locked.sms_credit_balance_toman = after
                locked.save(update_fields=["sms_credit_balance_toman", "updated_at"])
        return current, deducted, after

    # Organization and its SMS wallet live in public schema. Never update that
    # tenant row while the active connection is inside a workshop schema.
    if schema_context is not None and getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        with schema_context("public"):
            return debit()
    return debit()


def charge_organization_sms_wallet(organization, amount_toman: Decimal) -> Decimal:
    """Idempotency is handled by the caller; this function performs one locked debit."""
    return _charge_organization_sms_wallet(organization, Decimal(amount_toman or 0))


def refund_organization_sms_wallet(organization, amount_toman: Decimal) -> Decimal:
    """Credit a confirmed refund under the same public-schema wallet lock as debits."""
    amount = Decimal(amount_toman or 0)
    if not organization or amount <= 0:
        return Decimal("0")
    from saas.models import Organization
    try:
        from django_tenants.utils import schema_context
    except ImportError:  # pragma: no cover - local SQLite mode
        schema_context = None

    def credit():
        with transaction.atomic():
            locked = Organization.objects.select_for_update().get(pk=organization.pk)
            locked.sms_credit_balance_toman = Decimal(locked.sms_credit_balance_toman or 0) + amount
            locked.save(update_fields=["sms_credit_balance_toman", "updated_at"])
        return amount

    if schema_context is not None and getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        with schema_context("public"):
            return credit()
    return credit()


def maxsms_report_cost_toman(raw: Any) -> Decimal:
    """Extract the provider debit from an IPPanel/MaxSMS outbox report row.

    Provider installations expose the amount under slightly different keys.
    Generic provider `cost` fields are intentionally ignored unless the API
    explicitly identifies their currency. Current Edge documentation exposes
    a cost field without a stable currency definition, so guessing rial here
    could debit a workshop wallet incorrectly. The configured Super Admin
    tariff (or an explicitly unit-tagged provider amount) is authoritative.
    """
    row = raw.get("row", raw) if isinstance(raw, dict) else {}
    if not isinstance(row, dict):
        return Decimal("0")
    # Panelchi's documented `cost` is in SMS units, not currency. Let the
    # already-recorded per-message Toman estimate remain the accounting source.
    if row.get("uid") and "cost" in row and not any(
        key in row for key in ("price_unit", "cost_unit", "final_price_toman", "total_price_toman", "cost_toman", "amount_toman", "final_price_rial", "total_price_rial", "cost_rial", "amount_rial")
    ):
        return Decimal("0")
    declared_unit = str(row.get("price_unit") or row.get("cost_unit") or row.get("unit") or "").strip().lower()
    keys = (
        "final_price_toman", "total_price_toman", "cost_toman", "amount_toman",
        "final_price_rial", "total_price_rial", "cost_rial", "amount_rial",
        "final_price", "total_price", "message_price", "price", "cost", "amount",
    )
    for key in keys:
        value = _decimal(row.get(key))
        if value is None or value <= 0:
            continue
        key_unit = "toman" if "toman" in key else "rial" if "rial" in key else declared_unit
        if key_unit not in {"toman", "irr", "rial", "ریال"}:
            continue
        amount = value / Decimal("10") if key_unit in {"rial", "irr", "ریال"} else value
        return max(Decimal("0"), amount).quantize(Decimal("1"))
    return Decimal("0")


def normalize_iran_phone(phone: str, *, e164: bool = False) -> str:
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    if digits.startswith("0098"):
        digits = digits[4:]
    elif digits.startswith("98"):
        digits = digits[2:]
    if digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10 or not digits.startswith("9"):
        raise ValueError("شماره گیرنده معتبر نیست.")
    return f"+98{digits}" if e164 else f"0{digits}"


def normalize_sender(sender: str) -> str:
    value = str(sender or "").strip()
    if value.startswith("+"):
        return value
    digits = "".join(ch for ch in value if ch.isdigit())
    if digits.startswith("98"):
        return f"+{digits}"
    if digits.startswith("0") and len(digits) >= 10:
        return f"+98{digits[1:]}"
    return f"+98{digits}" if digits else value


def _read_response(response) -> tuple[Any, str]:
    body = response.read().decode("utf-8", "replace").strip()
    if not body:
        return None, body
    try:
        return json.loads(body), body
    except json.JSONDecodeError:
        return body.strip('"'), body


def _post_form(url: str, data: dict[str, Any], timeout: int = 12) -> tuple[Any, str]:
    request = Request(
        url,
        data=urlencode(data).encode("utf-8"),
        headers={
            "Accept": "application/json, application/problem+json",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "IranFixit/13",
        },
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        return _read_response(response)


def _json_request(url: str, *, method: str, token: str, payload: dict[str, Any] | None = None, timeout: int = 12) -> tuple[Any, str]:
    """Send JSON and keep structured provider errors instead of leaking escaped bodies."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        url,
        data=body,
        headers={
            "Accept": "application/json, application/problem+json",
            "Content-Type": "application/json",
            "Authorization": token.strip(),
            "User-Agent": "IranFixit/13",
        },
        method=method,
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            return _read_response(response)
    except HTTPError as exc:
        data, raw_body = _read_response(exc)
        if not isinstance(data, dict):
            data = {
                "_http_status": exc.code,
                "message": str(data or raw_body or exc.reason or "خطای سرویس پیامک"),
            }
        else:
            data.setdefault("_http_status", exc.code)
        return data, raw_body


def _provider_message(data: Any, raw_body: str, fallback: str) -> str:
    if isinstance(data, dict):
        meta = data.get("meta") or {}
        message = meta.get("message") or data.get("detail") or data.get("title") or data.get("message") or data.get("error")
        code = meta.get("message_code") or data.get("code") or data.get("statusCode") or data.get("_http_status")
        if message:
            return f"{message} (کد {code})" if code else str(message)
    return (raw_body or fallback)[:300]


def _provider_status_ok(value: Any) -> bool:
    """Normalize provider booleans instead of treating the string ``false`` as true."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    return str(value or "").strip().casefold() in {"1", "true", "ok", "success", "yes"}


def _message_outbox_ids(data: Any) -> list[str]:
    if not isinstance(data, dict):
        return []
    payload = data.get("data")
    candidates = []
    if isinstance(payload, dict):
        candidates = payload.get("message_outbox_ids") or payload.get("messages_outbox_ids") or payload.get("ids") or []
    elif isinstance(payload, list):
        candidates = payload
    if candidates in (None, ""):
        return []
    if not isinstance(candidates, (list, tuple, set)):
        candidates = [candidates]
    result = []
    for value in candidates:
        if isinstance(value, dict):
            value = value.get("messages_outbox_id") or value.get("message_outbox_id") or value.get("id")
        value = str(value or "").strip()
        if value:
            result.append(value)
    return result


def _invalid_pattern_response(result: SmsResult) -> bool:
    data = result.raw if isinstance(result.raw, dict) else {}
    meta = data.get("meta") or {}
    haystack = " ".join(
        str(value or "")
        for value in (
            result.error,
            meta.get("message"),
            meta.get("message_code"),
            data.get("_http_status"),
        )
    ).casefold()
    # Do not send a second, plain-text request for unrelated validation errors
    # such as blacklisted recipients. Only an inactive/missing pattern is safe
    # to fall back from.
    if str(data.get("_http_status") or "") == "422" and str(data.get("code") or "") != "3002":
        return False
    return (
        "پترن" in haystack
        and any(word in haystack for word in ("صحیح", "نامعتبر", "انتخاب", "وجود ندارد"))
    ) or str(data.get("_http_status") or "") == "422"


def _provider_credentials(setting) -> tuple[str, str, str]:
    """Environment variables override database values in production."""
    provider = setting.provider
    username = getattr(settings, "SMS_API_USERNAME", "") or setting.api_username
    secret = getattr(settings, "SMS_API_SECRET", "") or setting.api_secret or setting.api_key
    api_key = getattr(settings, "SMS_API_KEY", "") or setting.api_key or setting.api_secret
    if provider == "melipayamak":
        return username.strip(), secret.strip(), ""
    return "", "", api_key.strip()


def _maxsms_api_base(setting) -> str:
    """Return the Panelchi-compatible MaxSMS API root (not an endpoint URL)."""
    return (getattr(setting, "api_base_url", "") or MAXSMS_BASE_URL).strip().rstrip("/")


def _maxsms_headers_token(api_key: str) -> str:
    """Panelchi requires the API key to be sent as an Authorization Bearer token."""
    value = str(api_key or "").strip()
    return value if value.casefold().startswith("bearer ") else f"Bearer {value}"


def _maxsms_send_result(data: Any, raw_body: str, fallback: str) -> SmsResult:
    """Normalize Panelchi's 201 {data: {uid, status, cost}, meta: ...} response."""
    payload = data.get("data") if isinstance(data, dict) else None
    if not isinstance(payload, dict):
        return SmsResult(False, error=_provider_message(data, raw_body, fallback), raw=data)
    uid = str(payload.get("uid") or "").strip()
    status = str(payload.get("status") or "").strip().upper()
    accepted = {"CREATED", "SENDING", "SENT", "SEND_TO_TELE", "DELIVERED_TO_MOBILE", "DELIVERED_TO_TELE"}
    if not uid or (status and status not in accepted):
        detail = f"وضعیت پذیرش پیامک: {status}" if status else "شناسه پیامک از سرویس دریافت نشد."
        return SmsResult(False, error=f"{detail} {_provider_message(data, raw_body, fallback)}", raw=data)
    return SmsResult(True, message_id=uid, raw=data)


def _melipayamak_send(setting, recipient: str, message: str) -> SmsResult:
    username, secret, _ = _provider_credentials(setting)
    if not username or not secret:
        return SmsResult(False, error="نام کاربری و رمز/API Key ملی پیامک کامل نیست.")
    if not setting.sender_number:
        return SmsResult(False, error="شماره فرستنده ملی پیامک ثبت نشده است.")
    data, raw_body = _post_form(
        setting.api_base_url or MELIPAYAMAK_SEND_URL,
        {
            "username": username,
            "password": secret,
            "to": normalize_iran_phone(recipient),
            "from": setting.sender_number.strip(),
            "text": message,
            "isflash": "false",
        },
    )
    value = data
    status = None
    error_text = ""
    if isinstance(data, dict):
        value = data.get("Value", data.get("value", data.get("RetValue", data.get("returnValue"))))
        status = data.get("RetStatus", data.get("retStatus"))
        error_text = str(data.get("StrRetStatus") or data.get("message") or "")
    value_text = str(value or "").strip()
    known_errors = {"0", "2", "3", "4", "5", "6", "7", "9", "10", "11", "12", "14", "15", "16", "17", "18", "35", "-108", "-109", "-110"}
    success = bool(value_text and value_text not in known_errors and not value_text.startswith("-"))
    if status not in (None, "", 1, "1", True):
        success = False
    if not success:
        return SmsResult(False, error=error_text or f"خطای ملی پیامک: {value_text or raw_body[:180]}", raw=data)
    return SmsResult(True, message_id=value_text, raw=data)



def _melipayamak_pattern_send(setting, recipient: str, pattern_code: str, pattern_params: dict[str, Any]) -> SmsResult:
    username, secret, _ = _provider_credentials(setting)
    if not username or not secret:
        return SmsResult(False, error="نام کاربری و رمز/API Key ملی پیامک کامل نیست.")
    if not pattern_code:
        return SmsResult(False, error="Body ID پترن ملی پیامک ثبت نشده است.")
    ordered_values = [str(value) for value in pattern_params.values()]
    if not ordered_values:
        return SmsResult(False, error="برای پترن ملی پیامک حداقل یک مقدار متغیر لازم است.")
    data, raw_body = _post_form(
        setting.api_base_url or MELIPAYAMAK_PATTERN_URL,
        {"username": username, "password": secret, "text": ";".join(ordered_values), "to": normalize_iran_phone(recipient), "bodyId": pattern_code},
    )
    value = data.get("Value", data.get("value")) if isinstance(data, dict) else data
    status = data.get("RetStatus", data.get("retStatus")) if isinstance(data, dict) else None
    error_text = str(data.get("StrRetStatus") or data.get("message") or "") if isinstance(data, dict) else ""
    value_text = str(value or "").strip()
    success = bool(value_text and not value_text.startswith("-") and value_text not in {"0", "2", "3", "4", "5", "6", "7", "9", "10", "11", "12", "14", "15", "16", "17", "18", "35"})
    if status not in (None, "", 1, "1", True): success = False
    return SmsResult(True, message_id=value_text, raw=data) if success else SmsResult(False, error=error_text or f"خطای پترن ملی پیامک: {value_text or raw_body[:180]}", raw=data)


def _maxsms_pattern_send(setting, recipient: str, pattern_code: str, pattern_params: dict[str, Any]) -> SmsResult:
    _, _, api_key = _provider_credentials(setting)
    if not api_key:
        return SmsResult(False, error="API Key مکس اس‌ام‌اس ثبت نشده است.")
    if not setting.sender_number:
        return SmsResult(False, error="شماره فرستنده مکس اس‌ام‌اس ثبت نشده است.")
    if not pattern_code:
        return SmsResult(False, error="کد پترن مکس اس‌ام‌اس ثبت نشده است.")
    base_url = _maxsms_api_base(setting)
    data, raw_body = _json_request(
        f"{base_url}/sms/pattern", method="POST", token=_maxsms_headers_token(api_key),
        payload={"pattern": pattern_code, "variables": {str(k): str(v) for k, v in pattern_params.items()}, "recipient": normalize_iran_phone(recipient, e164=True), "sourceNumber": MAXSMS_SOURCE_NUMBER},
    )
    normalized = _maxsms_send_result(data, raw_body, "MaxSMS pattern request failed.")
    meta = {"status": normalized.success}
    ids = [normalized.message_id] if normalized.message_id else []
    if not _provider_status_ok(meta.get("status")):
        return SmsResult(False, error=_provider_message(data, raw_body, "ارسال پترن مکس اس‌ام‌اس ناموفق بود."), raw=data)
    return normalized

def _melipayamak_balance(setting) -> SmsResult:
    username, secret, _ = _provider_credentials(setting)
    if not username or not secret:
        return SmsResult(False, error="اطلاعات ورود ملی پیامک کامل نیست.")
    data, raw_body = _post_form(
        setting.credit_api_url or MELIPAYAMAK_CREDIT_URL,
        {"username": username, "password": secret},
    )
    value = data
    status = None
    error_text = ""
    if isinstance(data, dict):
        value = data.get("Value", data.get("value"))
        status = data.get("RetStatus", data.get("retStatus"))
        error_text = str(data.get("StrRetStatus") or data.get("message") or "")
    balance = _decimal(value)
    if balance is None or status not in (None, "", 1, "1", True):
        return SmsResult(False, error=error_text or f"دریافت اعتبار ملی پیامک ناموفق بود: {raw_body[:180]}", raw=data)
    return SmsResult(True, balance=balance, balance_unit="sms", raw=data)


def _maxsms_send(setting, recipient: str, message: str) -> SmsResult:
    _, _, api_key = _provider_credentials(setting)
    if not api_key:
        return SmsResult(False, error="API Key مکس اس‌ام‌اس ثبت نشده است.")
    if not setting.sender_number:
        return SmsResult(False, error="شماره فرستنده مکس اس‌ام‌اس ثبت نشده است.")
    base_url = _maxsms_api_base(setting)
    data, raw_body = _json_request(
        f"{base_url}/sms/send",
        method="POST",
        token=_maxsms_headers_token(api_key),
        payload={
            "message": message,
            "recipients": [normalize_iran_phone(recipient, e164=True)],
            "sourceNumber": MAXSMS_SOURCE_NUMBER,
        },
    )
    normalized = _maxsms_send_result(data, raw_body, "MaxSMS send request failed.")
    success = normalized.success
    ids = [normalized.message_id] if normalized.message_id else []
    if not success:
        return SmsResult(False, error=_provider_message(data, raw_body, "ارسال مکس اس‌ام‌اس ناموفق بود."), raw=data)
    return normalized


def _maxsms_balance(setting) -> SmsResult:
    _, _, api_key = _provider_credentials(setting)
    if not api_key:
        return SmsResult(False, error="API Key مکس اس‌ام‌اس ثبت نشده است.")
    configured_url = (getattr(setting, "credit_api_url", "") or "").strip().rstrip("/")
    url = configured_url or f"{_maxsms_api_base(setting)}/account/info"
    data, raw_body = _json_request(url, method="GET", token=_maxsms_headers_token(api_key))
    payload = data.get("data") if isinstance(data, dict) else None
    wallet = payload.get("wallet") if isinstance(payload, dict) else None
    balance = _decimal(wallet.get("availableBalance")) if isinstance(wallet, dict) else None
    meta = {"status": balance is not None}
    if not _provider_status_ok(meta.get("status")) or balance is None:
        return SmsResult(False, error=str(meta.get("message") or raw_body[:180] or "دریافت اعتبار مکس اس‌ام‌اس ناموفق بود."), raw=data)
    unit_code = str(wallet.get("unit") or "").strip().upper() if isinstance(wallet, dict) else ""
    return SmsResult(True, balance=balance, balance_unit="sms" if unit_code == "SMS_UNIT" else "unknown", raw=data)


def get_sms_balance(setting, *, save: bool = True) -> SmsResult:
    try:
        if setting.provider == "melipayamak":
            result = _melipayamak_balance(setting)
        elif setting.provider == "maxsms":
            result = _maxsms_balance(setting)
        elif setting.provider in {"mock", "manual"} or setting.dry_run:
            result = SmsResult(True, balance=setting.last_credit_balance, balance_unit=setting.last_credit_unit or "unknown", dry_run=True)
        else:
            result = SmsResult(False, error="دریافت موجودی برای این سرویس پیاده‌سازی نشده است.")
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300] if hasattr(exc, "read") else ""
        result = SmsResult(False, error=f"خطای HTTP {exc.code}: {detail or exc.reason}")
    except (URLError, TimeoutError, OSError) as exc:
        result = SmsResult(False, error=f"ارتباط با سرویس پیامک برقرار نشد: {exc}")
    except Exception as exc:  # defensive provider boundary
        result = SmsResult(False, error=f"خطای غیرمنتظره سرویس پیامک: {exc}")

    if save:
        fields = ["last_credit_checked_at", "last_connection_status", "last_error", "updated_at"]
        setting.last_credit_checked_at = timezone.now()
        if result.success:
            setting.last_connection_status = "connected"
            setting.last_error = ""
            if result.balance is not None:
                setting.last_credit_balance = result.balance
                setting.last_credit_unit = result.balance_unit or "unknown"
                fields.extend(["last_credit_balance", "last_credit_unit"])
        else:
            setting.last_connection_status = "error"
            setting.last_error = result.error[:500]
        with _provider_schema_context(setting):
            setting.save(update_fields=list(dict.fromkeys(fields)))
        if result.success and result.balance is not None:
            try:
                from .models import WorkshopProfile

                workshop = WorkshopProfile.current()
                workshop.sms_credit_balance = result.balance
                workshop.save(update_fields=["sms_credit_balance", "updated_at"])
            except Exception:
                pass
    return result


def send_sms(setting, recipient: str, message: str, *, refresh_balance: bool = True, pattern_code: str = "", pattern_params: dict[str, Any] | None = None, organization=None, charge_wallet: bool = True) -> SmsResult:
    message = str(message or "").strip()
    if organization is not None:
        try:
            from saas.services import subscription_state_for
            if not subscription_state_for(organization).get("sms_wallet_enabled"):
                return SmsResult(False, error="ارسال پیامک در پلن رایگان فعال نیست. ابتدا پلن غیررایگان تهیه کنید.")
        except Exception:
            return SmsResult(False, error="وضعیت اشتراک پیامک قابل بررسی نیست.")
    if not message:
        return SmsResult(False, error="متن پیامک خالی است.")
    try:
        normalized = normalize_iran_phone(recipient)
    except ValueError as exc:
        return SmsResult(False, error=str(exc))

    before_balance = Decimal(getattr(setting, "last_credit_balance", 0) or 0)
    # MaxSMS/IPPanel charges are read from the provider account itself.  Read a
    # fresh balance immediately before sending so the per-message delta is not
    # calculated from a stale dashboard value.
    if refresh_balance and setting.provider == "maxsms" and not setting.dry_run:
        fresh_before = get_sms_balance(setting, save=True)
        if fresh_before.success and fresh_before.balance is not None:
            before_balance = Decimal(fresh_before.balance)
    tenant_charge = sms_wallet_charge_toman(setting, message)
    if organization is not None and tenant_charge <= 0:
        return SmsResult(False, error="تعرفه پیامک در تنظیمات سوپرادمین ثبت نشده است؛ ارسال انجام نشد.")
    if organization is not None and Decimal(getattr(organization, "sms_credit_balance_toman", 0) or 0) < tenant_charge:
        return SmsResult(False, error="شارژ پیامکی این پنل کافی نیست. ابتدا از کاتالوگ امکانات، شارژ پیامک خریداری کنید.")

    if setting.dry_run or setting.provider == "mock":
        result = SmsResult(True, message_id=f"DRY-{timezone.now().strftime('%Y%m%d%H%M%S')}", dry_run=True)
    elif setting.provider == "manual":
        return SmsResult(False, error="سرویس روی حالت دستی است؛ ارسال API انجام نشد.")
    else:
        try:
            if pattern_code:
                params = pattern_params or {}
                if setting.provider == "melipayamak":
                    result = _melipayamak_pattern_send(setting, normalized, pattern_code, params)
                elif setting.provider == "maxsms":
                    result = _maxsms_pattern_send(setting, normalized, pattern_code, params)
                else:
                    result = SmsResult(False, error="ارسال پترن برای سرویس انتخاب‌شده پشتیبانی نمی‌شود.")
                # A stale/incorrect provider pattern must not block intake notifications.
                # Fall back to ordinary text while preserving the provider response for logs.
                if not result.success and _invalid_pattern_response(result):
                    pattern_error = result.error
                    if setting.provider == "melipayamak":
                        fallback_result = _melipayamak_send(setting, normalized, message)
                    elif setting.provider == "maxsms":
                        fallback_result = _maxsms_send(setting, normalized, message)
                    else:
                        fallback_result = result
                    if fallback_result.success:
                        fallback_result.raw = {
                            "fallback": "text",
                            "pattern_error": pattern_error,
                            "provider": result.raw,
                            "text_provider": fallback_result.raw,
                        }
                        result = fallback_result
                    else:
                        result = SmsResult(
                            False,
                            error=f"پترن نامعتبر بود و ارسال متن عادی نیز ناموفق شد: {fallback_result.error}",
                            raw={"pattern": result.raw, "fallback": fallback_result.raw},
                        )
            elif setting.provider == "melipayamak":
                result = _melipayamak_send(setting, normalized, message)
            elif setting.provider == "maxsms":
                result = _maxsms_send(setting, normalized, message)
            else:
                result = SmsResult(False, error="این سرویس هنوز در نسخه عملیاتی فعال نیست.")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300] if hasattr(exc, "read") else ""
            result = SmsResult(False, error=f"خطای HTTP {exc.code}: {detail or exc.reason}")
        except (URLError, TimeoutError, OSError) as exc:
            result = SmsResult(False, error=f"ارتباط با سرویس پیامک برقرار نشد: {exc}")
        except Exception as exc:
            result = SmsResult(False, error=f"خطای غیرمنتظره سرویس پیامک: {exc}")

    setting.last_connection_status = "connected" if result.success else "error"
    setting.last_error = "" if result.success else result.error[:500]
    with _provider_schema_context(setting):
        setting.save(update_fields=["last_connection_status", "last_error", "updated_at"])

    result.balance_before = before_balance
    if result.success and organization is not None and not result.dry_run:
        after_balance = result.balance if result.balance is not None else Decimal(getattr(setting, "last_credit_balance", 0) or 0)
        result.provider_cost_toman = _estimate_sms_charge_toman(setting, message, before_balance, after_balance)
        if charge_wallet and tenant_charge > 0:
            (
                result.wallet_balance_before_toman,
                result.charged_amount_toman,
                result.wallet_balance_after_toman,
            ) = charge_organization_sms_wallet_with_balance(organization, tenant_charge)
    # Debit tenant credit as soon as the provider accepts the send. A separate
    # balance-refresh request must never delay the tenant-side charge.
    if result.success and refresh_balance and not result.dry_run:
        balance_result = get_sms_balance(setting, save=True)
        if balance_result.success:
            result.balance = balance_result.balance
            result.balance_unit = balance_result.balance_unit
    return result


def get_maxsms_outbox_status(setting, message_id: str) -> SmsResult:
    """Read the authoritative IPPanel/MaxSMS outbox state for one bulk code."""
    message_id = str(message_id or "").strip()
    if not message_id:
        return SmsResult(False, error="کد بالک پیامک ثبت نشده است.")
    if setting.provider != "maxsms":
        return SmsResult(False, error="گزارش آنلاین وضعیت فقط برای مکس اس‌ام‌اس فعال است.")
    _, _, api_key = _provider_credentials(setting)
    if not api_key:
        return SmsResult(False, error="API Key مکس اس‌ام‌اس ثبت نشده است.")
    base_url = _maxsms_api_base(setting)
    try:
        data, raw_body = _json_request(
            f"{base_url}/sms/delivery?{urlencode({'uids[]': message_id})}",
            method="GET",
            token=_maxsms_headers_token(api_key),
        )
    except (URLError, TimeoutError, OSError) as exc:
        return SmsResult(False, error=f"ارتباط با گزارش پیامک برقرار نشد: {exc}")
    meta = {"status": isinstance(data.get("data"), list)} if isinstance(data, dict) else {}
    if not _provider_status_ok(meta.get("status")):
        return SmsResult(False, error=_provider_message(data, raw_body, "دریافت گزارش پیامک ناموفق بود."), raw=data)
    rows = data.get("data") if isinstance(data, dict) else []
    row = next((item for item in rows if isinstance(item, dict) and str(item.get("uid") or "") == message_id), None)
    if row is None:
        return SmsResult(False, error="MaxSMS did not return a delivery row for this UID.", raw=data)
    status = str(row.get("status") or "").strip().upper()
    state_id = (
        "6" if status in {"DELIVERED_TO_MOBILE", "DELIVERED_TO_TELE"}
        else "3" if status in {"FAILED", "REJECTED", "CANCELED", "SENDING_ERROR", "NOT_DELIVERED_TO_MOBILE", "BLOCKED_LIST"}
        else "1" if status in {"CREATED", "SENDING", "SENT", "SEND_TO_TELE"}
        else ""
    )
    return SmsResult(True, message_id=message_id, raw={"state_id": state_id, "status": status, "row": row})
