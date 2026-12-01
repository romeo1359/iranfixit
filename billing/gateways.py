"""Payment gateway adapters for Iranian PSPs.

Credentials are provided by ``PaymentGatewaySetting`` and never accepted from the
public request. Every callback is verified server-to-server before a transaction
is marked paid.
"""
from __future__ import annotations

import base64
import json
import hmac
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlparse
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from xml.etree import ElementTree
from xml.sax.saxutils import escape as xml_escape

from django.conf import settings
from django.urls import reverse


class GatewayError(Exception):
    def __init__(self, message: str, *, raw: Any = None):
        super().__init__(message)
        self.message = message
        self.raw = raw


@dataclass
class StartResult:
    token: str
    redirect_url: str = ""
    form_action: str = ""
    form_fields: dict[str, str] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    safe_request: dict[str, Any] = field(default_factory=dict)


@dataclass
class VerifyResult:
    success: bool
    reference_id: str = ""
    sale_reference_id: str = ""
    card_pan: str = ""
    raw: dict[str, Any] = field(default_factory=dict)
    message: str = ""


def _post_json(
    url: str,
    payload: dict[str, Any],
    timeout: int,
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    request_headers = {"Accept": "application/json", "Content-Type": "application/json"}
    request_headers.update(headers or {})
    request = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=request_headers,
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            raw = json.loads(body)
        except ValueError:
            raw = {"status": exc.code, "body": body[:1000]}
        raise GatewayError(f"خطای HTTP {exc.code} از درگاه پرداخت.", raw=raw) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise GatewayError("ارتباط امن با درگاه پرداخت برقرار نشد.", raw={"error": str(exc)}) from exc
    try:
        data = json.loads(body)
    except ValueError as exc:
        raise GatewayError("پاسخ درگاه ساختار JSON معتبر ندارد.", raw={"body": body[:1000]}) from exc
    if not isinstance(data, dict):
        raise GatewayError("پاسخ درگاه قابل پردازش نیست.", raw={"body": data})
    return data


def _soap_call(url: str, method: str, params: dict[str, Any], timeout: int) -> str:
    fields = "".join(f"<web:{name}>{xml_escape(str(value))}</web:{name}>" for name, value in params.items())
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
        'xmlns:web="http://interfaces.core.sw.bps.com/">'
        f"<soapenv:Body><web:{method}>{fields}</web:{method}></soapenv:Body>"
        "</soapenv:Envelope>"
    )
    request = Request(
        url,
        data=body.encode("utf-8"),
        headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": ""},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            response_body = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        response_body = exc.read().decode("utf-8", errors="replace")
        raise GatewayError(f"خطای HTTP {exc.code} از وب‌سرویس ملت.", raw={"body": response_body[:1200]}) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise GatewayError("ارتباط با وب‌سرویس به‌پرداخت ملت برقرار نشد.", raw={"error": str(exc)}) from exc
    try:
        root = ElementTree.fromstring(response_body)
        for element in root.iter():
            if element.tag.rsplit("}", 1)[-1] == "return":
                return (element.text or "").strip()
    except ElementTree.ParseError as exc:
        raise GatewayError("پاسخ XML درگاه ملت معتبر نیست.", raw={"body": response_body[:1200]}) from exc
    raise GatewayError("پاسخ وب‌سرویس ملت فاقد مقدار return است.", raw={"body": response_body[:1200]})


def _callback_value(callback: dict[str, Any], *names: str) -> str:
    lower = {str(k).lower(): v for k, v in callback.items()}
    for name in names:
        value = callback.get(name)
        if value is None:
            value = lower.get(name.lower())
        if value is not None:
            return str(value).strip()
    return ""



def _payment_description(payment):
    purpose = payment.get_purpose_display() if hasattr(payment, "get_purpose_display") else "آنلاین"
    repair = getattr(payment, "repair", None)
    code = getattr(repair, "code", "") if repair is not None else ""
    if code:
        return f"پرداخت {purpose} قبض {code}"
    customer = getattr(payment, "customer_name", "") or getattr(payment, "customer_phone", "")
    return f"پرداخت {purpose}" + (f" - {customer}" if customer else "")

def start_payment(setting, payment, callback_url: str, mobile: str = "") -> StartResult:
    adapters = {
        "sep": _start_sep,
        "zarinpal": _start_zarinpal,
        "zibal": _start_zibal,
        "mellat": _start_mellat,
        "sadad": _start_sadad,
    }
    adapter = adapters.get(setting.gateway)
    if not adapter:
        raise GatewayError("درگاه انتخاب‌شده در سیستم پشتیبانی نمی‌شود.")
    if not setting.is_active or not setting.is_configured:
        raise GatewayError("تنظیمات این درگاه کامل یا فعال نیست.")
    return adapter(setting, payment, callback_url, mobile)


def verify_payment(setting, payment, callback: dict[str, Any]) -> VerifyResult:
    adapters = {
        "sep": _verify_sep,
        "zarinpal": _verify_zarinpal,
        "zibal": _verify_zibal,
        "mellat": _verify_mellat,
        "sadad": _verify_sadad,
    }
    adapter = adapters.get(setting.gateway)
    if not adapter:
        raise GatewayError("درگاه انتخاب‌شده در سیستم پشتیبانی نمی‌شود.")
    return adapter(setting, payment, callback)


# SEP -----------------------------------------------------------------------

def _start_sep(setting, payment, callback_url, mobile):
    payload = {
        "action": "token",
        "TerminalId": setting.terminal_id,
        "Amount": payment.amount_rial,
        "ResNum": payment.order_id,
        "RedirectUrl": callback_url,
        "CellNumber": mobile or "",
    }
    data = _post_json(setting.request_url, payload, setting.timeout_seconds)
    token = str(data.get("token") or data.get("Token") or "")
    status = data.get("status", data.get("Status"))
    if not token or str(status) not in {"1", "True", "true"}:
        raise GatewayError(str(data.get("errorDesc") or data.get("description") or "درخواست توکن سپ ناموفق بود."), raw=data)
    return StartResult(
        token=token,
        form_action=setting.payment_url,
        form_fields={"Token": token},
        raw=data,
        safe_request={"Amount": payment.amount_rial, "ResNum": payment.order_id, "RedirectUrl": callback_url},
    )


def _verify_sep(setting, payment, callback):
    state = _callback_value(callback, "State", "state", "Status")
    ref_num = _callback_value(callback, "RefNum", "refNum", "RefNumber") or payment.reference_id
    if state and state.upper() not in {"OK", "SUCCESS", "1"}:
        return VerifyResult(False, raw=callback, message="پرداخت در صفحه سپ لغو یا ناموفق شد.")
    if not ref_num:
        return VerifyResult(False, raw=callback, message="شماره مرجع سپ در callback وجود ندارد.")
    data = _post_json(
        setting.verify_url,
        {"RefNum": ref_num, "TerminalNumber": int(setting.terminal_id) if setting.terminal_id.isdigit() else setting.terminal_id},
        setting.timeout_seconds,
    )
    success = data.get("Success") is True or str(data.get("ResultCode", data.get("status", ""))) in {"0", "1", "200"}
    detail = data.get("TransactionDetail") or {}
    verified_order_id = str(detail.get("ResNum") or data.get("ResNum") or "")
    if verified_order_id and verified_order_id != payment.order_id:
        return VerifyResult(False, raw=data, message="شناسه سفارش تاییدشده سپ با تراکنش ثبت‌شده تطابق ندارد.")
    amount = detail.get("OrginalAmount", detail.get("OriginalAmount", data.get("Amount")))
    if amount not in (None, "") and int(float(amount)) != payment.amount_rial:
        return VerifyResult(False, raw=data, message="مبلغ تاییدشده سپ با مبلغ تراکنش تطابق ندارد.")
    return VerifyResult(
        success,
        reference_id=ref_num,
        sale_reference_id=str(detail.get("RRN") or detail.get("TraceNo") or data.get("TraceNo") or ""),
        card_pan=str(detail.get("MaskedPan") or callback.get("SecurePan") or ""),
        raw=data,
        message="" if success else str(data.get("ResultDescription") or data.get("errorDesc") or "تایید سپ ناموفق بود."),
    )


# Zarinpal ------------------------------------------------------------------

def _zarinpal_urls(setting):
    if not setting.sandbox:
        return setting.request_url, settings.ZARINPAL_CHECKOUT_BASE_URL, setting.verify_url
    return (
        "https://sandbox.zarinpal.com/pg/v4/payment/request.json",
        "https://sandbox.zarinpal.com/pg/StartPay",
        "https://sandbox.zarinpal.com/pg/v4/payment/verify.json",
    )


def zarinpal_interstitial_url(authority: str, *, sandbox: bool = False) -> str:
    """Return a first-party payment handoff URL on the registered site domain."""
    route_name = "payments:zarinpal_sandbox_continue" if sandbox else "payments:zarinpal_continue"
    path = reverse(route_name, kwargs={"authority": authority})
    base = (
        getattr(settings, "PAYMENT_PUBLIC_SITE_URL", "")
        or getattr(settings, "PUBLIC_SITE_URL", "")
        or ""
    ).strip().rstrip("/")
    return f"{base}{path}" if base else path


def zarinpal_referrer_url() -> str:
    """Canonical first-party origin sent with ZarinPal's server-side request."""
    base = (
        getattr(settings, "PAYMENT_PUBLIC_SITE_URL", "")
        or getattr(settings, "PUBLIC_SITE_URL", "")
        or ""
    ).strip().rstrip("/")
    if not base:
        raise GatewayError("دامنه اصلی پرداخت برای شروع امن زرین‌پال تنظیم نشده است.")
    return f"{base}/"


def _start_zarinpal(setting, payment, callback_url, mobile):
    request_url, payment_url, _verify_url = _zarinpal_urls(setting)
    payload = {
        "merchant_id": setting.merchant_id,
        "currency": "IRT",
        "amount": int(payment.amount_toman),
        "description": _payment_description(payment),
        "callback_url": callback_url,
        "metadata": {"mobile": mobile or "", "order_id": payment.order_id},
    }
    data = _post_json(
        request_url,
        payload,
        setting.timeout_seconds,
        headers={"Referer": zarinpal_referrer_url()},
    )
    response_data = data.get("data") or {}
    code = response_data.get("code")
    authority = str(response_data.get("authority") or "")
    if int(code or 0) != 100 or not authority:
        errors = data.get("errors") or response_data
        try:
            error_code = int((errors or {}).get("code", 0)) if isinstance(errors, dict) else 0
        except (TypeError, ValueError):
            error_code = 0
        if error_code == -14:
            callback_domain = urlparse(callback_url).hostname or callback_url
            raise GatewayError(
                f"دامنه آدرس بازگشت با دامنه ثبت‌شده ترمینال زرین‌پال یکسان نیست. "
                f"دامنه ترمینال را روی {callback_domain} ثبت کنید.", raw=errors
            )
        raise GatewayError("زرین‌پال توکن پرداخت صادر نکرد.", raw=errors)
    return StartResult(
        token=authority,
        redirect_url=zarinpal_interstitial_url(authority, sandbox=bool(setting.sandbox)),
        raw=data,
        safe_request={k: v for k, v in payload.items() if k != "merchant_id"},
    )


def _verify_zarinpal(setting, payment, callback):
    status = _callback_value(callback, "Status")
    callback_authority = _callback_value(callback, "Authority")
    authority = callback_authority or payment.authority or payment.token
    if status.upper() != "OK":
        return VerifyResult(False, raw=callback, message="پرداخت توسط کاربر لغو شد یا ناموفق بود.")
    if not authority:
        return VerifyResult(False, raw=callback, message="Authority زرین‌پال دریافت نشد.")
    expected_authority = payment.authority or payment.token
    if callback_authority and expected_authority and not hmac.compare_digest(callback_authority, expected_authority):
        return VerifyResult(False, raw=callback, message="Authority بازگشتی زرین‌پال با تراکنش ثبت‌شده تطابق ندارد.")
    _request_url, _payment_url, verify_url = _zarinpal_urls(setting)
    data = _post_json(
        verify_url,
        {"merchant_id": setting.merchant_id, "amount": int(payment.amount_toman), "authority": authority},
        setting.timeout_seconds,
    )
    response_data = data.get("data") or {}
    code = int(response_data.get("code") or 0)
    success = code in {100, 101}
    verified_amount = response_data.get("amount")
    if success and verified_amount not in (None, "") and int(float(verified_amount)) != int(payment.amount_toman):
        return VerifyResult(False, raw=data, message="مبلغ تاییدشده زرین‌پال با مبلغ تراکنش تطابق ندارد.")
    return VerifyResult(
        success,
        reference_id=str(response_data.get("ref_id") or ""),
        card_pan=str(response_data.get("card_pan") or ""),
        raw=data,
        message="" if success else "تایید تراکنش زرین‌پال ناموفق بود.",
    )


# Zibal ---------------------------------------------------------------------

def _start_zibal(setting, payment, callback_url, mobile):
    merchant = setting.merchant_id or ("zibal" if setting.sandbox else "")
    payload = {
        "merchant": merchant,
        "amount": payment.amount_rial,
        "callbackUrl": callback_url,
        "orderId": payment.order_id,
        "mobile": mobile or "",
        "description": _payment_description(payment),
    }
    data = _post_json(setting.request_url, payload, setting.timeout_seconds)
    track_id = str(data.get("trackId") or "")
    if int(data.get("result") or 0) != 100 or not track_id:
        raise GatewayError(str(data.get("message") or "زیبال شناسه پرداخت صادر نکرد."), raw=data)
    return StartResult(
        token=track_id,
        redirect_url=f"{setting.payment_url.rstrip('/')}/{track_id}",
        raw=data,
        safe_request={k: v for k, v in payload.items() if k != "merchant"},
    )


def _verify_zibal(setting, payment, callback):
    success_flag = _callback_value(callback, "success")
    callback_track_id = _callback_value(callback, "trackId")
    track_id = callback_track_id or payment.token
    if success_flag and success_flag not in {"1", "true", "True"}:
        return VerifyResult(False, raw=callback, message="پرداخت در زیبال لغو یا ناموفق شد.")
    if callback_track_id and payment.token and callback_track_id != payment.token:
        return VerifyResult(False, raw=callback, message="شناسه بازگشتی زیبال با تراکنش ثبت‌شده تطابق ندارد.")
    merchant = setting.merchant_id or ("zibal" if setting.sandbox else "")
    data = _post_json(setting.verify_url, {"merchant": merchant, "trackId": track_id}, setting.timeout_seconds)
    success = int(data.get("result") or 0) == 100
    amount = data.get("amount")
    if success and amount not in (None, "") and int(float(amount)) != payment.amount_rial:
        return VerifyResult(False, raw=data, message="مبلغ تاییدشده زیبال با مبلغ تراکنش تطابق ندارد.")
    return VerifyResult(
        success,
        reference_id=str(data.get("refNumber") or data.get("refId") or track_id),
        card_pan=str(data.get("cardNumber") or ""),
        raw=data,
        message="" if success else str(data.get("message") or "تایید زیبال ناموفق بود."),
    )


# Mellat --------------------------------------------------------------------

def _mellat_base_params(setting, payment):
    return {
        "terminalId": setting.terminal_id,
        "userName": setting.username,
        "userPassword": setting.get_password(),
        "orderId": payment.order_id,
        "saleOrderId": payment.order_id,
    }


def _start_mellat(setting, payment, callback_url, mobile):
    now = datetime.now()
    params = _mellat_base_params(setting, payment) | {
        "amount": payment.amount_rial,
        "localDate": now.strftime("%Y%m%d"),
        "localTime": now.strftime("%H%M%S"),
        "additionalData": _payment_description(payment),
        "callBackUrl": callback_url,
        "payerId": "0",
    }
    result = _soap_call(setting.request_url, "bpPayRequest", params, setting.timeout_seconds)
    parts = [part.strip() for part in result.split(",")]
    if not parts or parts[0] != "0" or len(parts) < 2 or not parts[1]:
        raise GatewayError(f"درخواست پرداخت ملت با کد {parts[0] if parts else '-'} رد شد.", raw={"return": result})
    token = parts[1]
    return StartResult(
        token=token,
        form_action=setting.payment_url,
        form_fields={"RefId": token},
        raw={"return": result},
        safe_request={"orderId": payment.order_id, "amount": payment.amount_rial, "callBackUrl": callback_url},
    )


def _verify_mellat(setting, payment, callback):
    res_code = _callback_value(callback, "ResCode")
    callback_ref_id = _callback_value(callback, "RefId")
    sale_order_id = _callback_value(callback, "SaleOrderId") or payment.order_id
    sale_reference_id = _callback_value(callback, "SaleReferenceId")
    if res_code != "0":
        return VerifyResult(False, raw=callback, message=f"پرداخت ملت با کد {res_code or '-'} ناموفق بود.")
    if callback_ref_id and payment.token and callback_ref_id != payment.token:
        return VerifyResult(False, raw=callback, message="RefId بازگشتی ملت با تراکنش ثبت‌شده تطابق ندارد.")
    if sale_order_id != payment.order_id or not sale_reference_id:
        return VerifyResult(False, raw=callback, message="شناسه سفارش callback ملت معتبر نیست.")
    common = _mellat_base_params(setting, payment) | {
        "saleOrderId": sale_order_id,
        "saleReferenceId": sale_reference_id,
    }
    verify_code = _soap_call(setting.verify_url, "bpVerifyRequest", common, setting.timeout_seconds)
    if verify_code != "0":
        inquiry_code = _soap_call(setting.verify_url, "bpInquiryRequest", common, setting.timeout_seconds)
        if inquiry_code != "0":
            return VerifyResult(False, sale_reference_id=sale_reference_id, raw={"verify": verify_code, "inquiry": inquiry_code}, message="تراکنش ملت در استعلام نهایی تایید نشد.")
    settle_code = _soap_call(setting.verify_url, "bpSettleRequest", common, setting.timeout_seconds)
    success = settle_code in {"0", "45"}
    return VerifyResult(
        success,
        reference_id=sale_reference_id,
        sale_reference_id=sale_reference_id,
        card_pan=_callback_value(callback, "CardHolderInfo", "CardHolderPan"),
        raw={"verify": verify_code, "settle": settle_code},
        message="" if success else f"تسویه تراکنش ملت با کد {settle_code} کامل نشد.",
    )


# Sadad ---------------------------------------------------------------------

def _sadad_sign(value: str, key_value: str) -> str:
    try:
        from Crypto.Cipher import DES3
        from Crypto.Util.Padding import pad
    except ImportError as exc:  # pragma: no cover - deployment dependency
        raise GatewayError("کتابخانه pycryptodome برای امضای سداد نصب نشده است.") from exc
    try:
        key = base64.b64decode(key_value, validate=True)
    except Exception:
        key = key_value.encode("utf-8")
    if len(key) not in {16, 24}:
        raise GatewayError("کلید تراکنش سداد باید کلید معتبر TripleDES باشد.")
    try:
        key = DES3.adjust_key_parity(key)
        encrypted = DES3.new(key, DES3.MODE_ECB).encrypt(pad(value.encode("utf-8"), DES3.block_size))
    except ValueError as exc:
        raise GatewayError("کلید تراکنش سداد معتبر نیست.", raw={"error": str(exc)}) from exc
    return base64.b64encode(encrypted).decode("ascii")


def _start_sadad(setting, payment, callback_url, mobile):
    sign_source = f"{setting.terminal_id};{payment.order_id};{payment.amount_rial}"
    payload = {
        "TerminalId": setting.terminal_id,
        "MerchantId": setting.merchant_id,
        "Amount": payment.amount_rial,
        "SignData": _sadad_sign(sign_source, setting.get_api_key()),
        "ReturnUrl": callback_url,
        "LocalDateTime": datetime.now().strftime("%m/%d/%Y %I:%M:%S %p"),
        "OrderId": int(payment.order_id),
    }
    data = _post_json(setting.request_url, payload, setting.timeout_seconds)
    token = str(data.get("Token") or data.get("token") or "")
    res_code = str(data.get("ResCode", data.get("resCode", "")))
    if res_code != "0" or not token:
        raise GatewayError(str(data.get("Description") or data.get("description") or "سداد توکن پرداخت صادر نکرد."), raw=data)
    return StartResult(
        token=token,
        form_action=setting.payment_url,
        form_fields={"Token": token},
        raw=data,
        safe_request={"Amount": payment.amount_rial, "ReturnUrl": callback_url, "OrderId": payment.order_id},
    )


def _verify_sadad(setting, payment, callback):
    res_code = _callback_value(callback, "ResCode", "resCode")
    token = _callback_value(callback, "token", "Token") or payment.token
    callback_order_id = _callback_value(callback, "OrderId", "orderId")
    if res_code and res_code != "0":
        return VerifyResult(False, raw=callback, message=f"پرداخت سداد با کد {res_code} ناموفق بود.")
    if callback_order_id and callback_order_id != payment.order_id:
        return VerifyResult(False, raw=callback, message="شناسه سفارش callback سداد معتبر نیست.")
    if token and payment.token and token != payment.token:
        return VerifyResult(False, raw=callback, message="توکن بازگشتی سداد با تراکنش ثبت‌شده تطابق ندارد.")
    if not token:
        return VerifyResult(False, raw=callback, message="توکن سداد در callback وجود ندارد.")
    data = _post_json(
        setting.verify_url,
        {"Token": token, "SignData": _sadad_sign(token, setting.get_api_key())},
        setting.timeout_seconds,
    )
    verify_code = str(data.get("ResCode", data.get("resCode", "")))
    success = verify_code == "0"
    amount = data.get("Amount", data.get("amount"))
    if success and amount not in (None, "") and int(float(amount)) != payment.amount_rial:
        return VerifyResult(False, raw=data, message="مبلغ تاییدشده سداد با مبلغ تراکنش تطابق ندارد.")
    return VerifyResult(
        success,
        reference_id=str(data.get("SystemTraceNo") or data.get("RetrivalRefNo") or data.get("ReferenceId") or ""),
        sale_reference_id=str(data.get("RetrivalRefNo") or ""),
        card_pan=str(data.get("CardHolderMaskedPan") or ""),
        raw=data,
        message="" if success else str(data.get("Description") or "تایید تراکنش سداد ناموفق بود."),
    )
