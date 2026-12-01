from __future__ import annotations

import re


def normalize_catalog_model_name(name: str, brand: str = "") -> str:
    """Return a concise model label while preserving the actual model identity.

    Uploaded spreadsheets sometimes repeat the parent brand (and for Samsung,
    the commercial family ``Galaxy``) inside every model name. The parent brand
    is already stored separately, so repeating it makes search lists noisy.
    """
    value = re.sub(r"\s+", " ", str(name or "").strip())
    parent = re.sub(r"\s+", " ", str(brand or "").strip())
    if not value:
        return ""
    if parent:
        value = re.sub(
            rf"^\s*{re.escape(parent)}(?:\s+|[-_/]+)",
            "",
            value,
            count=1,
            flags=re.IGNORECASE,
        ).strip(" -_/")
    if parent.casefold() == "samsung":
        value = re.sub(
            r"^\s*galaxy(?:\s+|[-_/]+)",
            "",
            value,
            count=1,
            flags=re.IGNORECASE,
        ).strip(" -_/")
    return value or str(name or "").strip()


def normalize_compatible_model_list(value: str, brand: str = "") -> str:
    rows: list[str] = []
    seen: set[str] = set()
    for raw in str(value or "").replace("،", ",").split(","):
        item = normalize_catalog_model_name(raw, brand)
        key = item.casefold()
        if item and key not in seen:
            seen.add(key)
            rows.append(item)
    return ", ".join(rows)
