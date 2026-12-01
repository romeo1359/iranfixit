import re
from datetime import datetime, time

import jdatetime
from django.core.exceptions import ValidationError
from django.utils import timezone


_DIGIT_TRANSLATION = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize_digits(value):
    return str(value or "").translate(_DIGIT_TRANSLATION).strip()


def parse_jalali_datetime(date_value, time_value="00:00"):
    """Convert a Persian-calendar date and local clock value to aware UTC time."""
    date_text = normalize_digits(date_value).replace("-", "/")
    time_text = normalize_digits(time_value or "00:00")
    match = re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", date_text)
    if not match:
        raise ValidationError("تاریخ شمسی را به شکل سال/ماه/روز انتخاب کنید.")
    try:
        year, month, day = map(int, match.groups())
        jalali_date = jdatetime.date(year, month, day)
        parsed_time = time.fromisoformat(time_text)
        local_naive = datetime.combine(jalali_date.togregorian(), parsed_time)
    except (TypeError, ValueError, OverflowError):
        raise ValidationError("تاریخ یا ساعت واردشده معتبر نیست.")
    return timezone.make_aware(local_naive, timezone.get_current_timezone())


def format_jalali_date(value):
    if not value:
        return ""
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    rendered = jdatetime.date.fromgregorian(date=value.date()).strftime("%Y/%m/%d")
    return rendered.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
