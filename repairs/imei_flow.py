from __future__ import annotations

import hashlib
import threading
import time
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings
from django.core.cache import cache
from devices.imei import (
    IMEI_OFF_VALUE,
    is_valid_luhn_imei,
    normalize_imei_for_storage,
    normalize_imei_input,
)


_L1_LOCK = threading.RLock()
_L1_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


@dataclass(slots=True)
class ImeiValidationResult:
    ok: bool
    imei: str = ""
    mode: str = "invalid"
    code: str = "INVALID_IMEI"
    message: str = "IMEI نامعتبر است."


@dataclass(slots=True)
class ImeiFlowTrace:
    validation: str = "pending"
    l1: str = "pending"
    l2: str = "pending"
    api: str = "pending"
    local: str = "pending"
    result: str = "pending"
    attempts: int = 0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "validation": self.validation,
            "l1": self.l1,
            "l2": self.l2,
            "api": self.api,
            "local": self.local,
            "result": self.result,
            "attempts": self.attempts,
            "notes": list(self.notes),
        }


def validate_imei(raw: Any) -> ImeiValidationResult:
    imei = normalize_imei_input(raw)
    if not imei:
        return ImeiValidationResult(
            ok=False,
            code="IMEI_EMPTY",
            message="شماره IMEI وارد نشده است.",
        )
    if imei == IMEI_OFF_VALUE:
        return ImeiValidationResult(
            ok=True,
            imei=imei,
            mode="manual_off",
            code="IMEI_OFF",
            message="IMEI در حالت خاموش/نامشخص است؛ برند والد و مدل همان برند را دستی انتخاب کنید.",
        )
    if not imei.isdigit() or len(imei) != 15:
        return ImeiValidationResult(
            ok=False,
            imei=imei,
            code="INVALID_IMEI",
            message="IMEI باید دقیقاً ۱۵ رقم باشد.",
        )
    if getattr(settings, "IMEI_VALIDATE_LUHN", True) and not is_valid_luhn_imei(imei):
        return ImeiValidationResult(
            ok=False,
            imei=imei,
            code="INVALID_IMEI",
            message="رقم کنترلی IMEI معتبر نیست؛ شماره را دوباره بررسی کنید.",
        )
    return ImeiValidationResult(
        ok=True,
        imei=imei,
        mode="online",
        code="IMEI_VALID",
        message="IMEI معتبر است.",
    )


def _tac(value: str) -> str:
    return normalize_imei_input(value)[:8]


def _cache_key(tac: str) -> str:
    digest = hashlib.sha256(tac.encode("ascii", "ignore")).hexdigest()
    return f"iranfixit:imei:l2:v2:{digest}"


def _sanitize_payload(payload: Any) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    brand = str(payload.get("brand") or "").strip()[:160]
    technical_model = str(payload.get("technical_model") or payload.get("model") or "").strip()[:180]
    marketing_name = str(payload.get("marketing_name") or payload.get("model") or technical_model or "").strip()[:180]
    if not brand or not (technical_model or marketing_name):
        return None
    return {
        "brand": brand,
        "technical_model": technical_model or marketing_name,
        "marketing_name": marketing_name or technical_model,
        "origin_source": str(payload.get("origin_source") or payload.get("source") or "unknown")[:40],
        "trusted": bool(payload.get("trusted")),
    }


def l1_get(imei_or_tac: str) -> dict[str, Any] | None:
    tac = _tac(imei_or_tac)
    if len(tac) != 8:
        return None
    now = time.monotonic()
    with _L1_LOCK:
        row = _L1_CACHE.get(tac)
        if not row:
            return None
        expires_at, payload = row
        if expires_at <= now:
            _L1_CACHE.pop(tac, None)
            return None
        return deepcopy(payload)


def l1_set(imei_or_tac: str, payload: dict[str, Any], ttl: int | None = None) -> bool:
    tac = _tac(imei_or_tac)
    cleaned = _sanitize_payload(payload)
    if len(tac) != 8 or not cleaned:
        return False
    ttl = max(30, int(ttl or getattr(settings, "IMEI_L1_CACHE_SECONDS", 300)))
    with _L1_LOCK:
        _L1_CACHE[tac] = (time.monotonic() + ttl, cleaned)
    return True


def l2_get(imei_or_tac: str) -> dict[str, Any] | None:
    tac = _tac(imei_or_tac)
    if len(tac) != 8:
        return None
    try:
        return _sanitize_payload(cache.get(_cache_key(tac)))
    except Exception:
        return None


def l2_set(imei_or_tac: str, payload: dict[str, Any], ttl: int | None = None) -> bool:
    tac = _tac(imei_or_tac)
    cleaned = _sanitize_payload(payload)
    if len(tac) != 8 or not cleaned:
        return False
    ttl = max(300, int(ttl or getattr(settings, "IMEI_L2_CACHE_SECONDS", 604800)))
    try:
        cache.set(_cache_key(tac), cleaned, timeout=ttl)
        return True
    except Exception:
        return False


def cache_identity(imei_or_tac: str, payload: dict[str, Any], *, l1_ttl: int | None = None, l2_ttl: int | None = None) -> None:
    l1_set(imei_or_tac, payload, l1_ttl)
    l2_set(imei_or_tac, payload, l2_ttl)


def clear_l1_cache() -> None:
    with _L1_LOCK:
        _L1_CACHE.clear()
