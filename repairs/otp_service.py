from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone

from config.client_ip import client_ip_address

from .models import OtpChallenge, SmsProviderSetting
from .sms_service import send_sms
from .sms_templates import render_configured_sms


OTP_LENGTHS = {
    "register": 4,
    "theft_report": 5,
    "password_reset": 6,
    "delivery_proxy": 5,
    "auction_seller": 5,
    "repair_tracking": 6,
    "online_repair": 6,
}

OTP_DEFAULT_VALIDITY_SECONDS = 120
OTP_THEFT_VALIDITY_SECONDS = 180


def otp_validity_seconds_for(purpose: str) -> int:
    return OTP_THEFT_VALIDITY_SECONDS if purpose == "theft_report" else OTP_DEFAULT_VALIDITY_SECONDS


def otp_length_for(purpose: str) -> int:
    return OTP_LENGTHS.get(purpose, 6)


@dataclass
class OtpResult:
    success: bool
    token: str = ""
    error: str = ""
    debug_code: str = ""
    workshop_code: str = ""
    expires_in: int = 0
    retry_after: int = 0


def _client_ip(request) -> str | None:
    return client_ip_address(request)


def _otp_rate_limit(phone: str, purpose: str, ip: str | None, now):
    window = now - timedelta(minutes=10)
    OtpChallenge.objects.filter(expires_at__lt=now - timedelta(days=1)).delete()
    latest = (
        OtpChallenge.objects.filter(phone=phone, purpose=purpose)
        .order_by("-created_at")
        .values("created_at")
        .first()
    )
    if latest:
        elapsed = max(0, int((now - latest["created_at"]).total_seconds()))
        if elapsed < 120:
            retry_after = 120 - elapsed
            return OtpResult(
                False,
                error=f"ارسال مجدد کد پس از {retry_after} ثانیه امکان‌پذیر است.",
                retry_after=retry_after,
            )
    if OtpChallenge.objects.filter(phone=phone, purpose=purpose, created_at__gte=window).count() >= 3:
        return OtpResult(False, error="برای این شماره درخواست‌های زیادی ثبت شده است؛ ۱۰ دقیقه بعد دوباره تلاش کنید.")
    if ip and OtpChallenge.objects.filter(ip_address=ip, created_at__gte=window).count() >= 10:
        return OtpResult(False, error="تعداد درخواست از این اتصال بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید.")
    return None


def create_decoy_otp(request, phone: str, purpose: str) -> OtpResult:
    """Create a non-deliverable challenge with real throttling.

    Used for account-recovery/registration privacy so public responses do not
    reveal whether a phone is registered. The random code is never returned or
    sent, while the token behaves like a normal challenge for timing/attempts.
    """
    now = timezone.now()
    ip = _client_ip(request)
    limited = _otp_rate_limit(phone, purpose, ip, now)
    if limited:
        return limited
    length = otp_length_for(purpose)
    lower = 10 ** (length - 1)
    decoy_code = str(secrets.randbelow(9 * lower) + lower)
    challenge = OtpChallenge.objects.create(
        phone=phone,
        purpose=purpose,
        code_hash=make_password(decoy_code),
        context_data={"decoy": "1"},
        expires_at=now + timedelta(minutes=2),
        ip_address=ip,
        user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:260],
    )
    return OtpResult(True, token=str(challenge.token), expires_in=120)


def create_and_send_otp(request, phone: str, purpose: str, *, context_extra: dict | None = None) -> OtpResult:
    now = timezone.now()
    ip = _client_ip(request)
    limited = _otp_rate_limit(phone, purpose, ip, now)
    if limited:
        return limited

    length = otp_length_for(purpose)
    lower = 10 ** (length - 1)
    code = str(secrets.randbelow(9 * lower) + lower)
    validity_seconds = otp_validity_seconds_for(purpose)
    expires_at = now + timedelta(seconds=validity_seconds)
    challenge = OtpChallenge.objects.create(
        phone=phone,
        purpose=purpose,
        code_hash=make_password(code),
        context_data={key: str(value or "") for key, value in (context_extra or {}).items()},
        expires_at=expires_at,
        ip_address=ip,
        user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:260],
    )
    provider = SmsProviderSetting.current()
    purpose_labels = {
        "register": "ثبت‌نام",
        "password_reset": "بازیابی رمز عبور",
        "theft_report": "ثبت گزارش سرقت",
        "delivery_proxy": "تحویل دستگاه به مراجعه‌کننده",
        "auction_seller": "ثبت درخواست مزایده",
        "repair_tracking": "پیگیری تعمیر",
        "online_repair": "درخواست تعمیر آنلاین",
    }
    label = purpose_labels.get(purpose, "تأیید حساب")
    template_code = {
        "register": "otp_registration",
        "password_reset": "password_reset_code",
        "theft_report": "theft_report_verification",
        "delivery_proxy": "delivery_proxy_verification",
        "auction_seller": "auction_seller_verification",
        "repair_tracking": "repair_tracking_verification",
        "online_repair": "repair_estimate_verification",
    }.get(purpose)
    fallback = f"کد تایید {label} ایران فیکسیت: {{verification_code}}\nاعتبار کد: {{expires_minutes}} دقیقه"
    context = {
        "site_name": "ایران فیکسیت",
        "phone": phone,
        "verification_code": code,
        "reset_code": code,
        "expires_minutes": "۳" if purpose == "theft_report" else "۲",
    }
    if context_extra:
        context.update({key: str(value or "") for key, value in context_extra.items()})
    rendered = render_configured_sms(template_code, context, fallback_body=fallback) if template_code else None
    message = rendered.body if rendered else fallback.format(**context)
    # تماس شبکه بیرون از تراکنش دیتابیس انجام می‌شود تا قفل غیرضروری ایجاد نشود.
    sms_result = send_sms(
        provider,
        phone,
        message,
        refresh_balance=True,
        pattern_code=rendered.pattern_code if rendered else "",
        pattern_params=rendered.pattern_params if rendered else None,
    )
    if not sms_result.success:
        challenge.delete()
        return OtpResult(False, error=f"ارسال کد تایید انجام نشد: {sms_result.error}")
    if sms_result.dry_run and not settings.DEBUG:
        challenge.delete()
        return OtpResult(False, error="سرویس پیامک در حالت تست است؛ برای production ارسال واقعی را فعال کنید.")
    challenge.provider_message_id = sms_result.message_id
    challenge.save(update_fields=["provider_message_id"])

    debug_code = code if settings.DEBUG and sms_result.dry_run else ""
    return OtpResult(
        True,
        token=str(challenge.token),
        debug_code=debug_code,
        workshop_code=(code if purpose == "delivery_proxy" else ""),
        expires_in=validity_seconds,
    )


def verify_otp(token: str, phone: str, purpose: str, code: str) -> OtpResult:
    try:
        challenge = OtpChallenge.objects.get(token=token, phone=phone, purpose=purpose)
    except (OtpChallenge.DoesNotExist, ValueError):
        return OtpResult(False, error="درخواست تایید معتبر نیست؛ کد جدید دریافت کنید.")
    if challenge.consumed_at:
        return OtpResult(False, error="این کد قبلاً استفاده شده است.")
    if challenge.expires_at <= timezone.now():
        return OtpResult(False, error="کد تایید منقضی شده است؛ کد جدید دریافت کنید.")
    if challenge.attempts >= 5:
        return OtpResult(False, error="تعداد تلاش مجاز تمام شده است؛ کد جدید دریافت کنید.")
    challenge.attempts += 1
    if not check_password(str(code or ""), challenge.code_hash):
        challenge.save(update_fields=["attempts"])
        return OtpResult(False, error="کد تایید صحیح نیست.")
    challenge.verified_at = timezone.now()
    challenge.save(update_fields=["attempts", "verified_at"])
    return OtpResult(True, token=str(challenge.token))


def verified_challenge(token: str, phone: str, purpose: str):
    try:
        challenge = OtpChallenge.objects.get(token=token, phone=phone, purpose=purpose)
    except (OtpChallenge.DoesNotExist, ValueError):
        return None
    if not challenge.is_usable:
        return None
    if (challenge.context_data or {}).get("decoy") == "1":
        return None
    return challenge


def consume_challenge(challenge) -> None:
    challenge.consumed_at = timezone.now()
    challenge.save(update_fields=["consumed_at"])
