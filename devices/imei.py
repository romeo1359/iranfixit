"""Canonical IMEI normalization shared by every intake/import path."""

from __future__ import annotations

from typing import Any


IMEI_OFF_VALUE = "000000000000000"
_DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


def normalize_imei_input(raw: Any) -> str:
    """Return the user-facing normalized value without deciding validity."""
    value = str(raw or "").translate(_DIGIT_TRANSLATION).strip()
    return value.replace("-", "").replace(" ", "").replace("\u200c", "")


def normalize_imei_for_storage(raw: Any) -> str | None:
    """Return the database representation; unavailable IMEI is always NULL."""
    value = normalize_imei_input(raw)
    if not value or value == IMEI_OFF_VALUE:
        return None
    return value


def is_unavailable_imei(raw: Any) -> bool:
    return normalize_imei_for_storage(raw) is None


def is_valid_luhn_imei(imei: str) -> bool:
    value = normalize_imei_input(imei)
    if len(value) != 15 or not value.isdigit() or value == IMEI_OFF_VALUE:
        return False
    total = 0
    for index, char in enumerate(value):
        digit = int(char)
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0
