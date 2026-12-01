from __future__ import annotations

import socket
import ssl
from datetime import datetime, timezone as datetime_timezone

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone


def configured_ssl_domains():
    domains = []
    public_domain = (getattr(settings, "PUBLIC_DOMAIN", "") or "").strip().lower()
    if public_domain:
        domains.extend([public_domain, f"www.{public_domain}"])
    domains.extend((getattr(settings, "ROLE_PANEL_DOMAINS", {}) or {}).values())
    if public_domain:
        domains.extend([f"pay.{public_domain}", f"api.{public_domain}"])
    return list(dict.fromkeys(domain for domain in domains if domain))


def _certificate_expiry(domain):
    context = ssl.create_default_context()
    with socket.create_connection((domain, 443), timeout=2.5) as sock:
        with context.wrap_socket(sock, server_hostname=domain) as tls_sock:
            not_after = tls_sock.getpeercert().get("notAfter")
    if not not_after:
        raise ValueError("certificate expiry was not returned")
    return datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=datetime_timezone.utc)


def platform_ssl_status(*, force_refresh=False):
    domains = configured_ssl_domains()
    primary = domains[0] if domains else ""
    cache_key = f"iranfixit:ssl-status:{primary or 'unset'}"
    if not force_refresh:
        cached = cache.get(cache_key)
        if cached:
            return cached
        try:
            from .models import PlatformDashboardSnapshot

            snapshot = PlatformDashboardSnapshot.objects.filter(key="ssl_status").only("payload").first()
            if snapshot and snapshot.payload:
                persisted = snapshot.payload
                expires_at = persisted.get("expires_at")
                if isinstance(expires_at, str):
                    try:
                        persisted["expires_at"] = datetime.fromisoformat(expires_at)
                    except ValueError:
                        pass
                cache.set(cache_key, persisted, 21600)
                return persisted
        except Exception:
            pass
    result = {
        "domain": primary,
        "domains": domains,
        "expires_at": None,
        "days_remaining": None,
        "status": "unavailable",
        "status_label": "گواهی قابل تشخیص نیست",
        "renewal_label": "پس از فعال‌سازی SSL نمایش داده می‌شود",
    }
    if not primary:
        result["status_label"] = "دامنه اصلی تنظیم نشده است"
    else:
        try:
            expires_at = _certificate_expiry(primary)
            days = (expires_at.date() - timezone.localdate()).days
            warning_days = max(1, int(getattr(settings, "SSL_RENEWAL_WARNING_DAYS", 30)))
            status = "expired" if days < 0 else ("renew" if days <= warning_days else "active")
            result.update({
                "expires_at": expires_at,
                "days_remaining": days,
                "status": status,
                "status_label": "منقضی" if status == "expired" else ("نیازمند تمدید" if status == "renew" else "فعال"),
                "renewal_label": "همین حالا تمدید شود" if days < 0 else f"{days} روز تا انقضا",
            })
        except (OSError, ssl.SSLError, ValueError, TimeoutError):
            pass
    cache.set(cache_key, result, 1800 if result["status"] == "unavailable" else 21600)
    try:
        from .models import PlatformDashboardSnapshot

        persisted = dict(result)
        if persisted.get("expires_at"):
            persisted["expires_at"] = persisted["expires_at"].isoformat()
        PlatformDashboardSnapshot.objects.update_or_create(
            key="ssl_status",
            defaults={"payload": persisted, "generated_at": timezone.now()},
        )
    except Exception:
        pass
    return result
