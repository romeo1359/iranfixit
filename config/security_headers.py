from __future__ import annotations

import secrets

from django.conf import settings


class SecurityHeadersMiddleware:
    """Security headers that also permit the project's HTTPS gateway/map calls."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # A fresh nonce is attached before template rendering so the small set of
        # non-executable JSON-LD blocks can remain inline without reopening CSP
        # for arbitrary inline JavaScript.
        nonce = secrets.token_urlsafe(18)
        request.csp_nonce = nonce
        response = self.get_response(request)
        directives = [
            "default-src 'self'",
            "base-uri 'self'",
            "object-src 'none'",
            "frame-ancestors 'none'",
            "form-action 'self' https:",
            "img-src 'self' data: blob: https:",
            "font-src 'self' data: https:",
            "style-src 'self' 'unsafe-inline'",
            f"script-src 'self' 'nonce-{nonce}'",
            "connect-src 'self' ws: wss:",
            "worker-src 'self' blob:",
            "manifest-src 'self'",
        ]
        # Only ask browsers to upgrade subresources when this response itself
        # is served over HTTPS. Test/staging hosts may intentionally run HTTP;
        # emitting this directive there makes browsers upgrade every local
        # stylesheet and script to HTTPS even when no TLS endpoint exists.
        if not settings.DEBUG and request.is_secure():
            directives.append("upgrade-insecure-requests")
        response.setdefault("Content-Security-Policy", "; ".join(directives))
        response.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), payment=(self), geolocation=(self)",
        )
        response.setdefault("Cross-Origin-Resource-Policy", "same-site")
        response.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        return response
