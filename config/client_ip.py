from __future__ import annotations

import ipaddress

from django.conf import settings


def _parsed_ip(value):
    try:
        return ipaddress.ip_address((value or "").strip())
    except ValueError:
        return None


def trusted_proxy_networks():
    networks = []
    for value in getattr(settings, "TRUSTED_PROXY_CIDRS", []):
        try:
            networks.append(ipaddress.ip_network(value, strict=False))
        except ValueError:
            continue
    return tuple(networks)


def client_ip_address(request, *, default=None):
    """Return a client IP without trusting spoofable forwarding headers."""
    remote_ip = _parsed_ip(request.META.get("REMOTE_ADDR") or "")
    networks = trusted_proxy_networks()
    remote_is_trusted = bool(
        getattr(settings, "DJANGO_BEHIND_PROXY", False)
        and remote_ip
        and any(remote_ip in network for network in networks)
    )
    if not remote_is_trusted:
        return str(remote_ip) if remote_ip else default

    chain = [
        parsed
        for parsed in (
            _parsed_ip(value)
            for value in (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")
        )
        if parsed is not None
    ]
    chain.append(remote_ip)
    for candidate in reversed(chain):
        if any(candidate in network for network in networks):
            continue
        return str(candidate)
    return str(remote_ip) if remote_ip else default
