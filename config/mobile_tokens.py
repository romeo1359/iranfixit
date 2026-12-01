"""Opaque, rotating credentials for the native IranFixit clients."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from config.api_common import ApiError
from saas.models import MobileApiSession


def token_hash(token: str, purpose: str) -> str:
    key = str(settings.SECRET_KEY).encode("utf-8")
    message = f"iranfixit-mobile:{purpose}:v1:{token}".encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def password_fingerprint(user) -> str:
    return token_hash(str(user.password or ""), "password-state")


def access_token_lifetime() -> int:
    return min(3600, max(60, int(getattr(settings, "MOBILE_API_ACCESS_TOKEN_SECONDS", 900))))


def refresh_token_lifetime() -> int:
    return min(90 * 86400, max(3600, int(getattr(settings, "MOBILE_API_REFRESH_TOKEN_SECONDS", 30 * 86400))))


def _new_pair():
    return secrets.token_urlsafe(32), secrets.token_urlsafe(48)


def _credential_payload(session: MobileApiSession, access_token: str, refresh_token: str):
    now = timezone.now()
    return {
        "token_type": "Bearer",
        "access_token": access_token,
        "access_expires_in": max(0, int((session.access_expires_at - now).total_seconds())),
        "refresh_token": refresh_token,
        "refresh_expires_in": max(0, int((session.refresh_expires_at - now).total_seconds())),
        "session_id": str(session.public_id),
    }


def issue_mobile_session(*, user, device_id: str, device_name: str = ""):
    access_token, refresh_token = _new_pair()
    now = timezone.now()
    session = MobileApiSession.objects.create(
        user=user,
        device_id=device_id,
        device_name=device_name,
        password_fingerprint=password_fingerprint(user),
        access_token_hash=token_hash(access_token, "access"),
        refresh_token_hash=token_hash(refresh_token, "refresh"),
        access_expires_at=now + timedelta(seconds=access_token_lifetime()),
        refresh_expires_at=now + timedelta(seconds=refresh_token_lifetime()),
        last_used_at=now,
    )
    return session, _credential_payload(session, access_token, refresh_token)


def rotate_refresh_token(raw_refresh_token: str):
    if not raw_refresh_token or len(raw_refresh_token) > 200:
        raise ApiError("refresh_token_invalid", "نشست معتبر نیست؛ دوباره وارد شوید.", 401)

    now = timezone.now()
    submitted_hash = token_hash(raw_refresh_token, "refresh")
    reuse_detected = False
    with transaction.atomic():
        session = (
            MobileApiSession.objects.select_for_update()
            .select_related("user")
            .filter(refresh_token_hash=submitted_hash)
            .first()
        )
        if not session:
            reused = MobileApiSession.objects.select_for_update().filter(
                previous_refresh_token_hash=submitted_hash,
                revoked_at__isnull=True,
            ).first()
            if reused:
                reused.revoked_at = now
                reused.save(update_fields=["revoked_at"])
                reuse_detected = True
        if reuse_detected:
            session = None
        if session and session.password_fingerprint != password_fingerprint(session.user):
            session.revoked_at = now
            session.save(update_fields=["revoked_at"])
            session = None
        if (
            not session
            or session.revoked_at
            or session.refresh_expires_at <= now
            or not session.user.is_active
        ):
            # Raise after leaving the transaction so refresh-reuse revocation is
            # committed instead of being rolled back with the error response.
            pass
        else:
            access_token, refresh_token = _new_pair()
            session.previous_refresh_token_hash = session.refresh_token_hash
            session.access_token_hash = token_hash(access_token, "access")
            session.refresh_token_hash = token_hash(refresh_token, "refresh")
            session.access_expires_at = now + timedelta(seconds=access_token_lifetime())
            session.refresh_expires_at = now + timedelta(seconds=refresh_token_lifetime())
            session.last_used_at = now
            session.save(update_fields=[
                "previous_refresh_token_hash", "access_token_hash", "refresh_token_hash",
                "access_expires_at", "refresh_expires_at", "last_used_at",
            ])

    if (
        not session or session.revoked_at or session.refresh_expires_at <= now
        or not session.user.is_active
    ):
        raise ApiError("refresh_token_invalid", "نشست معتبر نیست؛ دوباره وارد شوید.", 401)
    return session, _credential_payload(session, access_token, refresh_token)


def revoke_mobile_session(session: MobileApiSession) -> None:
    if session.revoked_at:
        return
    session.revoked_at = timezone.now()
    session.save(update_fields=["revoked_at"])
