from __future__ import annotations

import re
from collections import defaultdict

from django.conf import settings
from django.utils import timezone
from django.utils.crypto import salted_hmac

from saas.models import PlatformCatalogItem, PlatformRepairImeiHistory
from saas.services import public_schema_context


def normalize_imei(value):
    normalized = str(value or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    digits = "".join(ch for ch in normalized if ch.isdigit())
    return digits if len(digits) == 15 and digits != "0" * 15 else ""


def imei_history_hash(value):
    normalized = normalize_imei(value)
    return salted_hmac("saas.platform-imei-history.imei.v1", normalized, secret=settings.SECRET_KEY, algorithm="sha256").hexdigest() if normalized else ""


def repair_history_key(schema_name, repair_id):
    value = f"{schema_name}:{repair_id}"
    return salted_hmac("saas.platform-imei-history.repair.v1", value, secret=settings.SECRET_KEY, algorithm="sha256").hexdigest()


def update_repair_history(*, repair_id, organization_id, schema_name):
    """Upsert one pseudonymous entry. No customer, workshop, receipt, or raw IMEI is persisted."""
    if not schema_name or schema_name == "public":
        return
    from django_tenants.utils import schema_context
    from repairs.models import Repair, RepairIssueCost

    with schema_context(schema_name):
        repair = Repair.all_objects.select_related("device").only("pk", "organization_id", "status", "repair_result", "created_at", "device__imei", "device__brand", "device__model", "device__marketing_name").filter(pk=repair_id, organization_id=organization_id).first()
        if not repair:
            return
        device = repair.device
        imei_hash = imei_history_hash(getattr(device, "imei", ""))
        # This service receives the tenant schema and organization explicitly.
        # Do not use the tenant-scoped related manager here: background/system
        # calls may not have a current organization context and would silently
        # omit valid canonical issues from the shared history record.
        issue_uuids = list(dict.fromkeys(
            str(value)
            for value in RepairIssueCost.all_objects.filter(
                repair_id=repair.pk,
                organization_id=organization_id,
            )
            .exclude(canonical_issue_uuid__isnull=True)
            .values_list("canonical_issue_uuid", flat=True)
        ))
        device_label = " ".join(filter(None, [getattr(device, "brand", ""), getattr(device, "marketing_name", "") or getattr(device, "model", "")])).strip()[:180]
        status_label = repair.get_status_display()[:40]
        result_label = repair.get_repair_result_display()[:40]
        occurred_at = repair.created_at or timezone.now()

    key = repair_history_key(schema_name, repair_id)
    with public_schema_context():
        issue_labels = {
            str(row.canonical_id): row.name
            for row in PlatformCatalogItem.objects.filter(item_type="customer_issue", canonical_id__in=issue_uuids, is_active=True)
        }
        issue_label = "، ".join(dict.fromkeys(issue_labels[value] for value in issue_uuids if value in issue_labels))[:320]
        if imei_hash:
            PlatformRepairImeiHistory.objects.update_or_create(
                repair_key=key,
                defaults={
                    "imei_hash": imei_hash,
                    "device_label": device_label,
                    "issue_label": issue_label,
                    "status_label": status_label,
                    "result_label": result_label,
                    "occurred_at": occurred_at,
                },
            )
        else:
            PlatformRepairImeiHistory.objects.filter(repair_key=key).delete()


def latest_imei_history(imei, limit=3):
    digest = imei_history_hash(imei)
    if not digest:
        return []
    with public_schema_context():
        rows = PlatformRepairImeiHistory.objects.filter(imei_hash=digest).order_by("-occurred_at")[:max(1, min(int(limit), 3))]
        return list(rows)
