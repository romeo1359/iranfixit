from __future__ import annotations

from decimal import Decimal
import logging

from django.db import connection, transaction
from django.utils import timezone

from saas.analytics.catalog import resolve_catalog_item, validate_catalog_reference
from saas.services import public_schema_context


FINAL_STATUSES = {"done", "delivered"}
logger = logging.getLogger(__name__)


def _money(value):
    return Decimal(value or 0).quantize(Decimal("0.01"))


def _snapshot_issue(issue_cost):
    repair = issue_cost.repair
    device = repair.device
    organization = issue_cost.organization or repair.organization
    gross = _money(issue_cost.repair_cost)
    net = gross
    try:
        invoice = repair.invoice
        invoice_gross = sum((_money(row.repair_cost) for row in repair.issue_costs.all()), Decimal("0"))
        discount = _money(invoice.discount_amount)
        if invoice_gross > 0 and discount > 0:
            net = max(Decimal("0"), gross - (discount * gross / invoice_gross)).quantize(Decimal("0.01"))
    except Exception:
        pass
    return {
        "tenant_schema": getattr(connection, "schema_name", "public"),
        "organization_id": getattr(organization, "pk", None),
        "brand": device.brand,
        "model": device.marketing_name or device.model,
        "technical_model": device.technical_model or device.model,
        "model_uuid": device.canonical_model_uuid,
        "issue_uuid": issue_cost.canonical_issue_uuid,
        "issue_title": issue_cost.title,
        "source_repair_id": repair.pk,
        "source_issue_id": issue_cost.pk,
        "gross": gross,
        "net": net,
        "part_cost": _money(issue_cost.part_buy_price),
        "labor_cost": _money(issue_cost.technician_fee),
        "shop_profit": _money(issue_cost.shop_profit + issue_cost.part_profit),
        "extra_cost": _money(issue_cost.extra_cost),
        "part_quality": issue_cost.part_quality,
        "province": getattr(organization, "province", "") or "",
        "city": getattr(organization, "city", "") or "",
        "status": repair.status,
        "result": repair.repair_result,
        "is_colleague": bool(getattr(getattr(device, "customer", None), "is_colleague", False)),
        "eligible": repair.status in FINAL_STATUSES and repair.repair_result == "success" and issue_cost.is_done,
        "occurred_at": repair.delivered_at or repair.updated_at or repair.created_at,
        "source_updated_at": issue_cost.updated_at,
    }


def sync_repair_observation(issue_cost):
    """Idempotently copy one tenant issue into the public PII-free fact table."""
    from saas.models import PlatformRepairObservation

    snapshot = _snapshot_issue(issue_cost)
    if not snapshot["organization_id"] or not snapshot["source_issue_id"]:
        raise ValueError("A saved issue and organization are required for analytics sync.")

    model_item = validate_catalog_reference(snapshot["model_uuid"], "device_model")
    if not model_item:
        model_item = resolve_catalog_item(
            "device_model", snapshot["model"], parent_name=snapshot["brand"], technical_name=snapshot["technical_model"]
        ).item
    issue_item = validate_catalog_reference(snapshot["issue_uuid"], "customer_issue")
    if not issue_item:
        issue_item = resolve_catalog_item("customer_issue", snapshot["issue_title"]).item
    brand_item = getattr(model_item, "parent", None) if model_item else None
    if not brand_item:
        brand_item = resolve_catalog_item("device_brand", snapshot["brand"]).item

    key = f"{snapshot['tenant_schema']}:{snapshot['source_issue_id']}"
    defaults = {
        "organization_id": snapshot["organization_id"],
        "canonical_brand_id": getattr(brand_item, "pk", None),
        "canonical_model_id": getattr(model_item, "pk", None),
        "canonical_issue_id": getattr(issue_item, "pk", None),
        "source_repair_id": snapshot["source_repair_id"],
        "observation_key": key,
        "gross_price": snapshot["gross"],
        "net_price": snapshot["net"],
        "part_cost": snapshot["part_cost"],
        "labor_cost": snapshot["labor_cost"],
        "shop_profit": snapshot["shop_profit"],
        "extra_cost": snapshot["extra_cost"],
        "part_quality": snapshot["part_quality"],
        "province": snapshot["province"],
        "city": snapshot["city"],
        "repair_status": snapshot["status"],
        "repair_result": snapshot["result"],
        "is_colleague": snapshot["is_colleague"],
        # A finalized row without both canonical dimensions remains stored for
        # later reconciliation but cannot influence market statistics.
        "is_eligible": bool(snapshot["eligible"] and not snapshot["is_colleague"] and model_item and issue_item),
        "occurred_at": snapshot["occurred_at"],
        "source_updated_at": snapshot["source_updated_at"],
    }
    with public_schema_context(), transaction.atomic():
        observation, created = PlatformRepairObservation.objects.update_or_create(
            tenant_schema=snapshot["tenant_schema"], source_issue_id=snapshot["source_issue_id"], defaults=defaults
        )

    now = timezone.now()
    updates = {
        "gross_price_snapshot": snapshot["gross"], "net_price_snapshot": snapshot["net"],
        "price_snapshot_at": now, "analytics_synced_at": now,
    }
    if model_item and not issue_cost.repair.device.canonical_model_uuid:
        type(issue_cost.repair.device).all_objects.filter(pk=issue_cost.repair.device_id).update(
            canonical_model_uuid=model_item.canonical_id, canonical_model_key=model_item.canonical_key or ""
        )
    if issue_item and not issue_cost.canonical_issue_uuid:
        updates.update(canonical_issue_uuid=issue_item.canonical_id, canonical_issue_key=issue_item.canonical_key or "")
    type(issue_cost).all_objects.filter(pk=issue_cost.pk).update(**updates)
    return observation, created


def sync_repair_observations(repair):
    return [sync_repair_observation(row) for row in repair.issue_costs.select_related("repair__device", "organization")]


def safe_sync_repair_observations(repair):
    """Best-effort write-path hook; the idempotent backfill/retry command reconciles failures."""
    try:
        return sync_repair_observations(repair)
    except Exception:
        logger.exception("Repair analytics synchronization failed", extra={"repair_id": getattr(repair, "pk", None)})
        return []
