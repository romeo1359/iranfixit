from __future__ import annotations

from datetime import date, datetime
import re

from django.core.exceptions import ValidationError
from django.utils import timezone

_DIGIT_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize_date_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).translate(_DIGIT_TRANS).strip().replace("-", "/")


def parse_accounting_date(value, *, default=None) -> date:
    """Convert Jalali/Gregorian document input to a real Gregorian date.

    Accounting writes must never silently fall back to today's date when the
    operator supplied a document date. Empty values may use an explicit default.
    """
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = normalize_date_text(value)
    if not text:
        if default is not None:
            return default() if callable(default) else default
        raise ValidationError("تاریخ سند مالی الزامی است.")

    # Legacy imports may contain an ISO timestamp instead of a bare date. Keep
    # the date part, but reject arbitrary suffixes so malformed accounting
    # dates never silently become today's date.
    match = re.fullmatch(
        r"(\d{4})/(\d{1,2})/(\d{1,2})"
        r"(?:[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?",
        text,
    )
    if not match:
        raise ValidationError("تاریخ سند معتبر نیست؛ تاریخ شمسی را به شکل ۱۴۰۵/۰۶/۰۹ وارد کنید.")
    try:
        year, month, day = (int(part) for part in match.groups())
        if year < 1700:
            import jdatetime
            return jdatetime.date(year, month, day).togregorian()
        return date(year, month, day)
    except (ImportError, TypeError, ValueError, OverflowError):
        raise ValidationError("تاریخ سند معتبر نیست؛ تاریخ شمسی را به شکل ۱۴۰۵/۰۶/۰۹ وارد کنید.")


def today_accounting_date() -> date:
    return timezone.localdate()
