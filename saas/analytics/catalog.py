from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils.text import slugify

from saas.services import public_schema_context


BRAND_ALIASES = {
    "samsung": "samsung",
    "سامسونگ": "samsung",
    "xiaomi": "xiaomi",
    "شیائومی": "xiaomi",
    "شیاومی": "xiaomi",
    "apple": "apple",
    "اپل": "apple",
    "huawei": "huawei",
    "هواوی": "huawei",
    "honor": "honor",
    "آنر": "honor",
    "نوکیا": "nokia",
    "nokia": "nokia",
}


def normalize_catalog_text(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value or ""))
    value = value.translate(str.maketrans({"ي": "ی", "ك": "ک", "ة": "ه", "‌": " "}))
    value = re.sub(r"[^\w\u0600-\u06ff+.-]+", " ", value.casefold(), flags=re.UNICODE)
    return " ".join(value.split())


def normalized_brand(value: str) -> str:
    normalized = normalize_catalog_text(value)
    return BRAND_ALIASES.get(normalized, normalized)


def _brand_forms(value: str) -> set[str]:
    canonical = normalized_brand(value)
    return {alias for alias, target in BRAND_ALIASES.items() if target == canonical} | {canonical}




_DEVICE_TYPE_FAMILIES = {
    "mobile": ("گوشی", "موبایل", "گوشی موبایل", "تلفن همراه", "mobile", "smartphone", "phone"),
    "tablet": ("تبلت", "tablet", "ipad"),
    "laptop": ("لپ تاپ", "لپ‌تاپ", "لپتاپ", "notebook", "laptop"),
    "gadget": ("گجت", "کجت", "gadget", "wearable", "ساعت هوشمند", "اسمارت واچ"),
}


def normalize_device_type_key(value: str) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = text.translate(str.maketrans({"ي": "ی", "ك": "ک", "‌": " ", "–": "-", "—": "-"}))
    return re.sub(r"[\s_\-]+", "", text)


def device_type_family(value: str) -> str:
    key = normalize_device_type_key(value)
    if not key:
        return ""
    for family, aliases in _DEVICE_TYPE_FAMILIES.items():
        if any(normalize_device_type_key(alias) == key for alias in aliases):
            return family
    return key


def match_active_device_type(value: str, active_names) -> str:
    """Return the actual active Superadmin label matching a catalog category.

    Exact labels win. Known legacy synonyms such as «گوشی»/«موبایل» are
    treated as the same family, but an active catalog type must still exist.
    The function never creates or re-activates catalog data.
    """
    wanted_key = normalize_device_type_key(value)
    if not wanted_key:
        return ""
    names = [str(name or "").strip() for name in active_names if str(name or "").strip()]
    for name in names:
        if normalize_device_type_key(name) == wanted_key:
            return name
    wanted_family = device_type_family(value)
    for name in names:
        if device_type_family(name) == wanted_family:
            return name
    return ""

def canonical_key_for(item_type: str, name: str, *, parent_key: str = "") -> str:
    normalized = normalized_brand(name) if item_type == "device_brand" else normalize_catalog_text(name)
    token = slugify(normalized, allow_unicode=True).replace("-", "_") or "unknown"
    if item_type == "device_model":
        parent_token = (parent_key.split(":", 1)[-1] if parent_key else "unknown")
        return f"model:{parent_token}:{token}"[:240]
    if item_type == "customer_issue":
        return f"issue:{token}"[:240]
    return f"{item_type}:{token}"[:240]


@dataclass(frozen=True)
class CatalogMatch:
    item: object | None
    confidence: str
    reason: str

    @property
    def matched(self) -> bool:
        return self.item is not None


def validate_catalog_reference(canonical_id, item_type: str):
    if not canonical_id:
        return None
    try:
        canonical_id = UUID(str(canonical_id))
    except (TypeError, ValueError, AttributeError):
        return None
    from saas.models import PlatformCatalogItem

    with public_schema_context():
        return PlatformCatalogItem.objects.select_related("parent").filter(
            canonical_id=canonical_id, item_type=item_type, is_active=True
        ).first()


def resolve_catalog_item(item_type: str, name: str, *, parent_name: str = "", technical_name: str = "") -> CatalogMatch:
    """Resolve only deterministic catalog matches; ambiguous values stay unmatched."""
    from saas.models import PlatformCatalogItem

    normalized = normalized_brand(name) if item_type == "device_brand" else normalize_catalog_text(name)
    if not normalized and not technical_name:
        return CatalogMatch(None, "none", "empty")
    with public_schema_context():
        base = PlatformCatalogItem.objects.filter(item_type=item_type, is_active=True)
        if item_type == "device_brand":
            candidates = list(base.filter(normalized_name__in=_brand_forms(name)).only(
                "id", "name", "normalized_name", "canonical_id", "canonical_key"
            ))
        elif item_type == "device_model":
            parent_normalized = normalized_brand(parent_name)
            wanted = {normalize_catalog_text(name), normalize_catalog_text(technical_name)} - {""}
            candidates = []
            narrowed = base.select_related("parent").filter(
                Q(parent__normalized_name__in=_brand_forms(parent_name))
                | Q(parent_name__iexact=parent_name)
            ).filter(
                Q(normalized_name__in=wanted)
                | Q(name__iexact=name)
                | Q(factory_model_name__iexact=technical_name)
                | Q(factory_model_name__iexact=name)
            )
            for row in narrowed:
                row_parent = normalized_brand(row.parent.name if row.parent_id else row.parent_name)
                row_names = {normalize_catalog_text(row.name), normalize_catalog_text(row.factory_model_name)} - {""}
                if row_parent == parent_normalized and wanted.intersection(row_names):
                    candidates.append(row)
        else:
            candidates = list(base.filter(Q(normalized_name=normalized) | Q(name__iexact=name)))
        if len(candidates) == 1:
            return CatalogMatch(candidates[0], "exact", "unique_normalized_match")
        if len(candidates) > 1:
            return CatalogMatch(None, "ambiguous", f"{len(candidates)}_normalized_matches")
    return CatalogMatch(None, "none", "not_found")


def ensure_catalog_identity(item_type: str, name: str, *, parent=None, parent_name: str = "", **defaults):
    """Create/update a canonical item without merging existing ambiguous records."""
    from saas.models import PlatformCatalogItem

    with public_schema_context():
        match = resolve_catalog_item(item_type, name, parent_name=parent_name, technical_name=defaults.get("factory_model_name", ""))
        if match.item:
            item = match.item
            changed = []
            if parent and not item.parent_id:
                item.parent = parent
                changed.append("parent")
            if not item.normalized_name:
                item.normalized_name = normalize_catalog_text(item.name)
                changed.append("normalized_name")
            if not item.canonical_key:
                item.canonical_key = canonical_key_for(item_type, item.name, parent_key=getattr(parent, "canonical_key", "") or "")
                if PlatformCatalogItem.objects.exclude(pk=item.pk).filter(canonical_key=item.canonical_key).exists():
                    item.canonical_key = None
                changed.append("canonical_key")
            if changed:
                item.save(update_fields=changed + ["updated_at"])
            return item
        key = canonical_key_for(item_type, name, parent_key=getattr(parent, "canonical_key", "") or "")
        if PlatformCatalogItem.objects.filter(canonical_key=key).exists():
            key = None
        try:
            # A savepoint keeps the surrounding reception transaction usable
            # if another request creates this canonical row concurrently.
            with transaction.atomic():
                return PlatformCatalogItem.objects.create(
                    item_type=item_type,
                    name=name[:160],
                    parent=parent,
                    parent_name=(parent_name or getattr(parent, "name", ""))[:160],
                    normalized_name=normalize_catalog_text(name)[:180],
                    canonical_key=key,
                    **defaults,
                )
        except IntegrityError:
            return PlatformCatalogItem.objects.filter(
                item_type=item_type,
                name=name[:160],
                category=defaults.get("category", ""),
                parent_name=(parent_name or getattr(parent, "name", ""))[:160],
            ).first() or resolve_catalog_item(
                item_type,
                name,
                parent_name=parent_name,
                technical_name=defaults.get("factory_model_name", ""),
            ).item
