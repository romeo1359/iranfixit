from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from django.conf import settings

ALLOWED_LINK_HOSTS = {
    "iranfixit.ir",
    "www.iranfixit.ir",
    "127.0.0.1",
    "localhost",
}

BLOCKED_TERMS = {
    "فحش",
    "لعنتی",
    "کثافت",
    "بی شعور",
    "بیشعور",
    "احمق",
    "حرومزاده",
    "کلاهبردار",
}

CONTACT_LEAK_PATTERNS = [
    re.compile(r"\b(?:telegram|whatsapp|instagram|rubika|eitaa|bale)\b", re.I),
    re.compile(r"@[a-zA-Z0-9_]{4,}"),
    re.compile(r"(?:\+?98|0)?9\d{9}"),
]

LINK_RE = re.compile(r"(?P<url>(?:https?://|www\.)[^\s<>()]+)", re.I)


@dataclass(frozen=True)
class ModerationResult:
    ok: bool
    reason: str = ""
    category: str = ""


def _normalize(text: str) -> str:
    return (
        (text or "")
        .replace("ي", "ی")
        .replace("ك", "ک")
        .replace("\u200c", " ")
        .lower()
        .strip()
    )


def _host_for(url: str) -> str:
    candidate = url if "://" in url else f"https://{url}"
    try:
        return (urlparse(candidate).hostname or "").lower().lstrip(".")
    except Exception:
        return ""


def validate_chat_message(message: str) -> ModerationResult:
    text = _normalize(message)
    if not text:
        return ModerationResult(False, "متن پیام خالی است.", "empty")
    if len(text) > 1200:
        return ModerationResult(False, "متن پیام طولانی است.", "length")

    extra_terms = {
        _normalize(term)
        for term in getattr(settings, "CHAT_MODERATION_EXTRA_BLOCKED_TERMS", [])
        if _normalize(term)
    }
    for term in BLOCKED_TERMS | extra_terms:
        if term and term in text:
            return ModerationResult(False, "پیام شامل واژه نامناسب است و ارسال نشد.", "bad_word")

    for match in LINK_RE.finditer(text):
        host = _host_for(match.group("url"))
        if host and host not in ALLOWED_LINK_HOSTS:
            return ModerationResult(False, "ارسال لینک خارج از سایت در گفتگو مجاز نیست.", "external_link")

    for pattern in CONTACT_LEAK_PATTERNS:
        if pattern.search(text):
            return ModerationResult(False, "ارسال شماره تماس یا شناسه پیام‌رسان خارج از سامانه مجاز نیست.", "contact")

    return ModerationResult(True)
