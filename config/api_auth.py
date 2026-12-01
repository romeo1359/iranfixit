"""OTP and captcha contracts shared by public API workflows."""
from __future__ import annotations

import re

from django.contrib.auth import authenticate
from django.contrib.auth.hashers import check_password
from django.db import transaction
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.cache import never_cache

from config.api_common import ApiError, api_view, request_data, response
from config.mobile_tokens import issue_mobile_session, revoke_mobile_session, rotate_refresh_token
from repairs.auction_views import _auction_account_profile
from repairs.auth_views import users_for_login_identifier
from repairs.otp_service import create_and_send_otp, verify_otp
from repairs.server_captcha import issue_captcha, verify_captcha
from repairs.view_support import normalize_phone, only_digits
from saas.models import AccountProfile, MobileApiSession, Organization, OrganizationMembership


PUBLIC_PURPOSES = {"theft_report", "auction_seller", "mobile_login"}


def _json_body(request):
    if (request.content_type or "").split(";", 1)[0].strip().lower() != "application/json":
        raise ApiError("json_required", "درخواست باید با قالب application/json ارسال شود.", 415)
    return request_data(request)


def _account_profile(user):
    return AccountProfile.objects.filter(user_id=user.pk).first()


def _user_payload(user):
    profile = _account_profile(user)
    memberships = list(
        OrganizationMembership.objects.filter(
            user_id=user.pk,
            status="active",
            organization__status__in=["trial", "active"],
        ).select_related("organization").order_by("-is_primary", "organization__name", "id")
    )
    owned = list(
        Organization.objects.filter(
            owner_id=user.pk,
            status__in=["trial", "active"],
        ).order_by("name", "id")
    )
    workspace_rows = {}
    for membership in memberships:
        organization = membership.organization
        workspace_rows[organization.pk] = {
            "id": organization.pk,
            "name": organization.name,
            "slug": organization.slug,
            "type": organization.organization_type,
            "role": membership.role,
            "is_primary": membership.is_primary,
        }
    for organization in owned:
        workspace_rows.setdefault(organization.pk, {
            "id": organization.pk,
            "name": organization.name,
            "slug": organization.slug,
            "type": organization.organization_type,
            "role": "owner",
            "is_primary": False,
        })
    return {
        "user": {
            "id": user.pk,
            "username": user.get_username(),
            "email": user.email or "",
            "first_name": user.first_name or "",
            "last_name": user.last_name or "",
            "is_superadmin": bool(user.is_superuser),
        },
        "profile": {
            "role": getattr(profile, "public_role", ""),
            "phone": getattr(profile, "phone", ""),
            "status": getattr(profile, "status", ""),
        },
        "workspaces": list(workspace_rows.values()),
    }


@csrf_exempt
@never_cache
@api_view(["POST"])
def mobile_token(request):
    """Authenticate a native client and create a revocable device session."""
    data = _json_body(request)
    identifier = str(data.get("identifier") or data.get("phone") or "").strip()
    password = str(data.get("password") or "")
    device_id = str(data.get("device_id") or "").strip()
    device_name = str(data.get("device_name") or "").strip()[:120]
    if not identifier or len(identifier) > 150 or not password or len(password) > 256:
        raise ApiError("credentials_invalid", "نام کاربری/موبایل یا رمز عبور صحیح نیست.", 401)
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,100}", device_id):
        raise ApiError("device_id_invalid", "شناسه نصب برنامه معتبر نیست.", 422, {"device_id": "یک شناسه تصادفی پایدار برای نصب برنامه ارسال کنید."})

    valid_users = []
    for candidate in users_for_login_identifier(identifier)[:25]:
        if not candidate.is_active:
            continue
        authenticated = authenticate(request, username=candidate.username, password=password)
        if authenticated is not None:
            valid_users.append(authenticated)
    # Do not guess when legacy data maps the same phone/password to multiple
    # accounts. The exact username remains usable as an unambiguous identifier.
    if len(valid_users) != 1:
        raise ApiError("credentials_invalid", "نام کاربری/موبایل یا رمز عبور صحیح نیست.", 401)
    user = valid_users[0]
    profile = _account_profile(user)
    if user.is_superuser:
        raise ApiError("mobile_access_not_allowed", "ورود حساب مدیرکل از اپلیکیشن موبایل مجاز نیست.", 403)
    if not profile or profile.status != "active":
        raise ApiError("account_inactive", "حساب برای استفاده از سامانه فعال نیست.", 403)
    if profile.must_change_password:
        raise ApiError("password_change_required", "ابتدا رمز عبور حساب را تغییر دهید.", 403)

    _session, credentials = issue_mobile_session(
        user=user,
        device_id=device_id,
        device_name=device_name,
    )
    from saas.services import public_schema_context

    with public_schema_context():
        account = _user_payload(user)
    return response({**credentials, **account}, status=201)


@csrf_exempt
@never_cache
@api_view(["POST"])
def mobile_token_refresh(request):
    data = _json_body(request)
    session, credentials = rotate_refresh_token(str(data.get("refresh_token") or "").strip())
    profile = _account_profile(session.user)
    if not profile or profile.status != "active" or profile.must_change_password:
        revoke_mobile_session(session)
        raise ApiError("account_inactive", "حساب دیگر اجازه استفاده از اپلیکیشن را ندارد.", 403)
    return response(credentials)


@never_cache
@api_view(["GET"])
def mobile_sessions(request):
    if not request.user.is_authenticated:
        raise ApiError("authentication_required", "ابتدا وارد حساب شوید.", 401)
    now = timezone.now()
    rows = MobileApiSession.objects.filter(
        user_id=request.user.pk,
        revoked_at__isnull=True,
        refresh_expires_at__gt=now,
    ).order_by("-last_used_at", "-created_at")[:50]
    current_id = getattr(getattr(request, "mobile_api_session", None), "pk", None)
    return response([{
        "id": str(row.public_id),
        "device_name": row.device_name,
        "created_at": row.created_at.isoformat(),
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
        "refresh_expires_at": row.refresh_expires_at.isoformat(),
        "is_current": row.pk == current_id,
    } for row in rows])


@never_cache
@api_view(["POST"])
def mobile_logout(request):
    if not request.user.is_authenticated:
        raise ApiError("authentication_required", "ابتدا وارد حساب شوید.", 401)
    session = getattr(request, "mobile_api_session", None)
    if not session:
        raise ApiError("mobile_session_required", "برای خروج اپلیکیشن باید با توکن موبایل وارد شده باشید.", 400)
    revoke_mobile_session(session)
    return response({"revoked": True})


@never_cache
@api_view(["DELETE"])
def mobile_revoke_session(request, session_id):
    if not request.user.is_authenticated:
        raise ApiError("authentication_required", "ابتدا وارد حساب شوید.", 401)
    session = MobileApiSession.objects.filter(
        public_id=session_id,
        user_id=request.user.pk,
        revoked_at__isnull=True,
    ).first()
    if not session:
        raise ApiError("session_not_found", "نشست فعال پیدا نشد.", 404)
    revoke_mobile_session(session)
    return response({"revoked": True, "session_id": str(session.public_id)})


@never_cache
@api_view(["GET"])
def captcha(request):
    return response(issue_captcha())


@never_cache
@api_view(["POST"])
def otp_send(request):
    data = request_data(request)
    if not verify_captcha(data.get("captcha_token"), data.get("captcha_answer")):
        raise ApiError("captcha_invalid", "پاسخ کپچای امنیتی صحیح نیست.", 400)
    purpose = str(data.get("purpose") or "").strip()
    phone = normalize_phone(data.get("phone"))
    if purpose not in PUBLIC_PURPOSES:
        raise ApiError("purpose_invalid", "نوع اعتبارسنجی پشتیبانی نمی‌شود.", 400)
    if not re.fullmatch(r"09\d{9}", phone or ""):
        raise ApiError("phone_invalid", "شماره موبایل معتبر نیست.", 422, {"phone": "شماره باید ۱۱ رقم و با 09 شروع شود."})
    if purpose == "mobile_login":
        candidates = [user for user in users_for_login_identifier(phone) if user.is_active]
        eligible = []
        for user in candidates[:25]:
            profile = _account_profile(user)
            profile_phone = normalize_phone(getattr(profile, "phone", "") or user.get_username()) if profile else ""
            if not user.is_superuser and profile and profile.status == "active" and not profile.must_change_password and profile_phone == phone:
                eligible.append(user)
        # Do not disclose whether a phone is registered, inactive, or ambiguous.
        from repairs.otp_service import create_decoy_otp
        result = create_and_send_otp(request, phone, purpose) if len(eligible) == 1 else create_decoy_otp(request, phone, purpose)
        if not result.success and result.retry_after:
            raise ApiError("otp_rate_limited", "برای ارسال کد کمی بعد دوباره تلاش کنید.", 429,
                           {"retry_after": result.retry_after})
        # Keep the response indistinguishable when delivery fails: a transport
        # error must not become an account-enumeration signal.
        return response({"token": result.token, "expires_in": result.expires_in,
                         "message": "اگر شماره برای ورود مجاز باشد، کد تأیید ارسال می‌شود."}, status=201)
    if purpose == "auction_seller":
        if not request.user.is_authenticated:
            raise ApiError("authentication_required", "ارسال کد مزایده فقط برای حساب واردشده مجاز است.", 401)
        profile = _auction_account_profile(request.user)
        account_phone = normalize_phone(getattr(profile, "phone", "") or request.user.get_username()) if profile else ""
        if not account_phone or account_phone != phone:
            raise ApiError("phone_mismatch", "شماره موبایل با حساب فعال یکسان نیست.", 403)
    result = create_and_send_otp(request, phone, purpose)
    if not result.success:
        raise ApiError(
            "otp_send_failed",
            result.error or "ارسال کد انجام نشد.",
            429 if result.retry_after else 502,
            {"retry_after": result.retry_after} if result.retry_after else None,
        )
    payload = {"token": result.token, "expires_in": result.expires_in, "message": "کد تأیید ارسال شد."}
    if result.debug_code:
        payload["debug_code"] = result.debug_code
        payload["message"] = "کد در حالت توسعه ساخته شد."
    return response(payload, status=201)


@never_cache
@api_view(["POST"])
def otp_verify(request):
    data = request_data(request)
    purpose = str(data.get("purpose") or "").strip()
    if purpose not in PUBLIC_PURPOSES:
        raise ApiError("purpose_invalid", "نوع اعتبارسنجی پشتیبانی نمی‌شود.", 400)
    phone = normalize_phone(data.get("phone"))
    if purpose == "mobile_login":
        return _mobile_otp_login(request, data, phone)
    result = verify_otp(str(data.get("token") or "").strip(), phone, purpose, only_digits(data.get("code")))
    if not result.success:
        raise ApiError("otp_invalid", result.error or "کد تأیید معتبر نیست.", 422)
    return response({"verified_token": result.token, "phone": phone, "purpose": purpose})


def _mobile_otp_login(request, data, phone):
    from repairs.models import OtpChallenge
    from saas.services import public_schema_context

    token = str(data.get("token") or "").strip()
    code = only_digits(data.get("code"))
    device_id = str(data.get("device_id") or "").strip()
    device_name = str(data.get("device_name") or "").strip()[:120]
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,100}", device_id):
        raise ApiError("device_id_invalid", "شناسه نصب برنامه معتبر نیست.", 422)

    error = None
    payload = None
    with transaction.atomic():
        challenge = OtpChallenge.objects.select_for_update().filter(
            token=token, phone=phone, purpose="mobile_login"
        ).first()
        now = timezone.now()
        if not challenge or challenge.consumed_at or challenge.expires_at <= now or challenge.attempts >= 5:
            error = ApiError("otp_invalid", "کد تأیید معتبر نیست یا اعتبار آن پایان یافته است.", 401)
        else:
            challenge.attempts += 1
            if not check_password(code, challenge.code_hash) or (challenge.context_data or {}).get("decoy") == "1":
                challenge.save(update_fields=["attempts"])
                error = ApiError("otp_invalid", "کد تأیید معتبر نیست.", 422)
            else:
                candidates = [user for user in users_for_login_identifier(phone) if user.is_active]
                eligible = []
                for user in candidates[:25]:
                    profile = _account_profile(user)
                    profile_phone = normalize_phone(getattr(profile, "phone", "") or user.get_username()) if profile else ""
                    if not user.is_superuser and profile and profile.status == "active" and not profile.must_change_password and profile_phone == phone:
                        eligible.append(user)
                challenge.verified_at = now
                challenge.consumed_at = now
                challenge.save(update_fields=["attempts", "verified_at", "consumed_at"])
                if len(eligible) != 1:
                    error = ApiError("otp_invalid", "کد تأیید معتبر نیست یا اعتبار آن پایان یافته است.", 401)
                else:
                    _session, credentials = issue_mobile_session(
                        user=eligible[0], device_id=device_id, device_name=device_name
                    )
                    with public_schema_context():
                        account = _user_payload(eligible[0])
                    payload = {**credentials, **account}
    if error:
        raise error
    return response(payload, status=201)
