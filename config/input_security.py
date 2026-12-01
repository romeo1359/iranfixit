from __future__ import annotations

import html
import re
import unicodedata

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DANGEROUS_RE = re.compile(
    r"(?is)(?:<\s*/?\s*(?:script|iframe|object|embed|svg|math|style|link|meta|form)\b|"
    r"javascript\s*:|data\s*:\s*text/html|vbscript\s*:|on(?:error|load|click|focus|mouseover)\s*=|"
    r"\{\{.*?\}\}|\{%.*?%\})"
)


def safe_user_text(value, *, max_length: int = 4000, multiline: bool = True) -> str:
    """Normalize user text and remove control characters.

    Django templates still escape the returned value. This helper adds a second
    boundary for public forms and rejects common executable-markup payloads.
    """
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = html.unescape(text)
    text = _CONTROL_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not multiline:
        text = " ".join(text.split())
    else:
        text = "\n".join(line.rstrip() for line in text.splitlines()).strip()
    return text[:max_length].strip()


def validate_plain_text(value, *, field_label: str = "متن", max_length: int = 4000, multiline: bool = True):
    text = safe_user_text(value, max_length=max_length, multiline=multiline)
    if _DANGEROUS_RE.search(text):
        return text, f"{field_label} شامل کد یا نشانه‌گذاری غیرمجاز است. فقط متن ساده وارد کنید."
    return text, ""


def contains_dangerous_markup(value) -> bool:
    """Return True when a value contains executable markup/template injection."""
    text = safe_user_text(value, max_length=20000, multiline=True)
    return bool(_DANGEROUS_RE.search(text))
