from __future__ import annotations

import ipaddress

from django.conf import settings


def cookie_domain_for_host(host: str) -> str | None:
    host = (host or "").split(":", 1)[0].strip().lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        pass
    candidates = [getattr(settings, "PUBLIC_DOMAIN", "")]
    candidates.extend(getattr(settings, "PUBLIC_DOMAIN_ALIASES", ()))
    for domain in candidates:
        domain = (domain or "").strip().lower().lstrip(".")
        if not domain or domain.startswith("www."):
            continue
        if host == domain or host.endswith(f".{domain}"):
            return f".{domain}"
    return None


class DomainFamilyCookieMiddleware:
    """Share auth/CSRF cookies inside the current domain family only.

    This keeps iranfixit.ir and sonytel.ir independent while allowing a login
    on either apex to survive the role redirect to admin/workshop/user/etc.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        domain = cookie_domain_for_host(request.get_host())
        if not domain:
            return response
        for cookie_name in (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME):
            morsel = response.cookies.get(cookie_name)
            if morsel is not None:
                morsel["domain"] = domain
        return response
