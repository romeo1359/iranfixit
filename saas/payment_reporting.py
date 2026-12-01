from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import connection
from django.db.models import Q
from django.utils import timezone

from billing.models import PaymentTransaction, PersonalPaymentTransaction
from repairs.models import TheftReportPayment

from .models import Organization, SaasPurchaseInvoice
from .services import public_schema_context, tenant_schema_context


STATUS_LABELS = {
    "created": "ایجاد شده",
    "pending": "در انتظار نتیجه",
    "pending_payment": "در انتظار پرداخت",
    "paid": "پرداخت موفق",
    "manual_approved": "تأیید دستی",
    "failed": "ناموفق",
    "canceled": "لغو شده",
    "cancelled": "لغو شده",
    "expired": "منقضی شده",
    "draft": "پیش‌نویس",
}

TYPE_LABELS = {
    "repair_invoice": "فاکتور تعمیر",
    "pickup_fee": "کرایه پیک",
    "personal_debt": "لینک پرداخت بدهی",
    "theft_report": "ثبت گزارش سرقت",
    "module": "خرید ماژول",
    "module_bundle": "خرید بسته ماژول",
    "annual_panel": "اشتراک سالانه پنل",
    "sms_topup": "شارژ پیامک",
}


def _money(value):
    try:
        return Decimal(value or 0)
    except Exception:
        return Decimal("0")


def _mask_phone(value):
    value = str(value or "")
    if len(value) < 8:
        return value or "-"
    return f"{value[:4]}•••{value[-4:]}"


def _mask_card(value):
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(digits) < 8:
        return "-"
    return f"{digits[:4]}-••••-••••-{digits[-4:]}"


def _organization_label(obj, fallback):
    organization = getattr(obj, "organization", None)
    return getattr(organization, "name", "") or getattr(fallback, "name", "") or "بدون پنل"


def _base_row(*, source, source_label, obj, fallback_org=None, schema_name="public", payer="", phone="", title="", status=None, gateway="", reference="", paid_at=None, error="", needs_review=False, can_reconcile=False):
    normalized_status = status or getattr(obj, "status", "") or "created"
    if normalized_status == "manual_approved":
        effective_status = "paid"
    elif normalized_status == "pending_payment":
        effective_status = "pending"
    elif normalized_status == "cancelled":
        effective_status = "canceled"
    else:
        effective_status = normalized_status
    return {
        "source": source,
        "source_label": source_label,
        "organization": _organization_label(obj, fallback_org),
        "organization_id": getattr(obj, "organization_id", None) or getattr(fallback_org, "id", None),
        "schema_name": schema_name,
        "payer": payer or "-",
        "phone": _mask_phone(phone),
        "title": title or source_label,
        "amount": _money(getattr(obj, "amount_toman", 0)),
        "status": effective_status,
        "status_label": STATUS_LABELS.get(normalized_status, normalized_status or "نامشخص"),
        "gateway": gateway or getattr(obj, "gateway_code", "") or "-",
        "order_id": str(getattr(obj, "order_id", "") or getattr(obj, "id", "")),
        "reference": str(reference or getattr(obj, "reference_id", "") or getattr(obj, "tracking_code", "") or "-"),
        "card": _mask_card(getattr(obj, "card_pan", "")),
        "created_at": getattr(obj, "created_at", None),
        "paid_at": paid_at or getattr(obj, "paid_at", None),
        "error": str(error or getattr(obj, "failure_message", "") or "")[:500],
        "notification_error": str(getattr(obj, "notification_error", "") or "")[:500],
        "public_id": str(getattr(obj, "public_id", "") or ""),
        "needs_review": bool(needs_review or can_reconcile),
        "can_reconcile": bool(can_reconcile),
        "callback_attempts": int(getattr(obj, "callback_attempts", 0) or 0),
        "last_callback_at": getattr(obj, "last_callback_at", None),
    }


def _apply_common_filters(queryset, *, cutoff, status_filter, gateway_filter, organization_filter, search, search_q):
    if cutoff is not None:
        queryset = queryset.filter(created_at__gte=cutoff)
    if status_filter:
        statuses = [status_filter]
        if status_filter == "pending":
            statuses.append("created")
        queryset = queryset.filter(status__in=statuses)
    if gateway_filter:
        queryset = queryset.filter(gateway_code=gateway_filter)
    if organization_filter:
        queryset = queryset.filter(organization_id=organization_filter)
    if search and search_q is not None:
        queryset = queryset.filter(search_q)
    return queryset


def collect_platform_payments(*, period="30", status_filter="", type_filter="", gateway_filter="", organization_filter=None, search="", limit=1500):
    import hashlib
    from django.core.cache import cache

    cache_key = "platform-payments-v3:" + hashlib.sha256(
        repr((period, status_filter, type_filter, gateway_filter, organization_filter, search, limit)).encode("utf-8")
    ).hexdigest()
    try:
        cached_report = cache.get(cache_key)
    except Exception:
        cached_report = None
    if cached_report is not None:
        return cached_report
    now = timezone.now()
    period_days = None if period == "all" else max(int(period or 30), 1)
    cutoff = None if period_days is None else now - timedelta(days=period_days)
    rows = []
    schema_errors = []
    source_truncated = False

    with public_schema_context():
        organizations = list(
            Organization.objects.filter(status__in=["trial", "active", "suspended"])
            .only("id", "name", "schema_name", "is_default")
            .order_by("name")
        )
        saas_qs = SaasPurchaseInvoice.objects.select_related("organization", "purchased_by")
        if cutoff is not None:
            saas_qs = saas_qs.filter(created_at__gte=cutoff)
        if organization_filter:
            saas_qs = saas_qs.filter(organization_id=organization_filter)
        if status_filter:
            if status_filter == "paid":
                saas_qs = saas_qs.filter(status__in=["paid", "manual_approved"])
            elif status_filter == "pending":
                saas_qs = saas_qs.filter(status="pending_payment")
            elif status_filter == "canceled":
                saas_qs = saas_qs.filter(status="cancelled")
            else:
                saas_qs = saas_qs.filter(status=status_filter)
        if gateway_filter:
            saas_qs = saas_qs.filter(gateway_code=gateway_filter)
        if type_filter:
            saas_qs = saas_qs.filter(kind=type_filter) if type_filter in {"module", "module_bundle", "annual_panel", "sms_topup"} else saas_qs.none()
        if search:
            saas_qs = saas_qs.filter(
                Q(title__icontains=search)
                | Q(tracking_code__icontains=search)
                | Q(organization__name__icontains=search)
                | Q(purchased_by__username__icontains=search)
            )
        saas_batch = list(saas_qs.order_by("-created_at")[:501])
        source_truncated = source_truncated or len(saas_batch) > 500
        saas_rows = saas_batch[:500]
        for obj in saas_rows:
            payer = ""
            if obj.purchased_by_id:
                payer = obj.purchased_by.get_full_name() or obj.purchased_by.username
            rows.append(_base_row(
                source=obj.kind,
                source_label=TYPE_LABELS.get(obj.kind, obj.get_kind_display()),
                obj=obj,
                fallback_org=obj.organization,
                payer=payer,
                title=obj.title,
                status=obj.status,
                gateway=obj.gateway_code,
                reference=obj.tracking_code,
                paid_at=obj.paid_at,
            ))

    schema_map = {}
    for org in organizations:
        if org.schema_name:
            schema_map.setdefault(org.schema_name, org)
    if organization_filter:
        selected = next((item for item in organizations if item.id == organization_filter), None)
        default = next((item for item in organizations if item.is_default), None)
        allowed = {getattr(selected, "schema_name", ""), getattr(default, "schema_name", "")}
        schema_map = {name: org for name, org in schema_map.items() if name in allowed}

    # Tenant transactions are intentionally queried only for a selected
    # workshop. The unscoped page still reports public SaaS invoices, but
    # avoids synchronous fan-out over every tenant schema.
    if not organization_filter:
        schema_map = {}
    if schema_map and organization_filter and connection.vendor == "postgresql" and getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        from types import SimpleNamespace
        from .tenant_payment_queries import collect_tenant_payment_rows
        schema_orgs = list(schema_map.values())
        tenant_rows, tenant_errors, tenant_truncated = collect_tenant_payment_rows(
            schema_orgs, cutoff=cutoff, status_filter=status_filter, type_filter=type_filter,
            gateway_filter=gateway_filter, organization_filter=organization_filter,
            search=search, limit=limit,
        )
        source_truncated = source_truncated or tenant_truncated
        schema_errors.extend(tenant_errors)
        organization_by_id = {org.id: org for org in organizations}
        for item in tenant_rows:
            source = item.get("source_code") or ""
            fallback_org = organization_by_id.get(item.get("organization_id"))
            obj = SimpleNamespace(**item)
            if source in {"repair_invoice", "pickup_fee"}:
                title = f"{TYPE_LABELS.get(source, source)} | قبض {item.get('repair_code') or '-'}"
                needs_review = bool(item.get("status") in {"created", "pending"} and item.get("verified_at") and item.get("reference_id"))
                can_reconcile = False
                payer = item.get("customer_name") or ""
                phone = item.get("customer_phone") or ""
            elif source == "personal_debt":
                title = f"پرداخت بدهی {item.get('customer_name') or ''}"
                needs_review = bool(item.get("status") in {"created", "pending"} and item.get("verified_at") and item.get("reference_id"))
                can_reconcile = False
                payer = item.get("customer_name") or ""
                phone = item.get("customer_phone") or ""
            else:
                title = f"ثبت سرقت IMEI {item.get('imei') or ''}"
                can_reconcile = bool(item.get("can_reconcile"))
                needs_review = can_reconcile
                payer = item.get("customer_name") or ""
                phone = item.get("customer_phone") or ""
            rows.append(_base_row(
                source=source, source_label=TYPE_LABELS.get(source, source), obj=obj,
                fallback_org=fallback_org, schema_name=item.get("schema_name") or "public",
                payer=payer, phone=phone, title=title, status=item.get("status"),
                gateway=item.get("gateway_code") or "", reference=item.get("reference_id") or "",
                paid_at=item.get("paid_at"), needs_review=needs_review, can_reconcile=can_reconcile,
            ))
        schema_map = {}

    for schema_name, fallback_org in schema_map.items():
        try:
            with tenant_schema_context(schema_name):
                if not type_filter or type_filter in {"repair_invoice", "pickup_fee"}:
                    q = PaymentTransaction.all_objects.select_related(
                        "organization", "repair", "repair__device", "repair__device__customer"
                    )
                    search_q = None
                    if search:
                        search_q = (
                            Q(order_id__icontains=search) | Q(reference_id__icontains=search)
                            | Q(repair__code__icontains=search) | Q(repair__device__customer__name__icontains=search)
                            | Q(repair__device__customer__phone__icontains=search)
                        )
                    q = _apply_common_filters(q, cutoff=cutoff, status_filter=status_filter, gateway_filter=gateway_filter, organization_filter=organization_filter, search=search, search_q=search_q)
                    if type_filter == "repair_invoice":
                        q = q.filter(purpose="invoice")
                    elif type_filter == "pickup_fee":
                        q = q.filter(purpose="pickup_fee")
                    batch = list(q.order_by("-created_at")[:401])
                    source_truncated = source_truncated or len(batch) > 400
                    items = batch[:400]
                    for obj in items:
                        customer = getattr(getattr(getattr(obj, "repair", None), "device", None), "customer", None)
                        source = "pickup_fee" if obj.purpose == "pickup_fee" else "repair_invoice"
                        rows.append(_base_row(
                            source=source,
                            source_label=TYPE_LABELS[source],
                            obj=obj,
                            fallback_org=fallback_org,
                            schema_name=schema_name,
                            payer=getattr(customer, "name", ""),
                            phone=getattr(customer, "phone", ""),
                            title=f"{TYPE_LABELS[source]} | قبض {getattr(obj.repair, 'code', '-')}",
                            needs_review=bool(obj.status in {"created", "pending"} and obj.verified_at and obj.reference_id),
                        ))

                if not type_filter or type_filter == "personal_debt":
                    q = PersonalPaymentTransaction.all_objects.select_related("organization", "party")
                    search_q = None
                    if search:
                        search_q = (
                            Q(order_id__icontains=search) | Q(reference_id__icontains=search)
                            | Q(customer_name__icontains=search) | Q(customer_phone__icontains=search)
                            | Q(party__name__icontains=search)
                        )
                    q = _apply_common_filters(q, cutoff=cutoff, status_filter=status_filter, gateway_filter=gateway_filter, organization_filter=organization_filter, search=search, search_q=search_q)
                    batch = list(q.order_by("-created_at")[:401])
                    source_truncated = source_truncated or len(batch) > 400
                    items = batch[:400]
                    for obj in items:
                        rows.append(_base_row(
                            source="personal_debt",
                            source_label=TYPE_LABELS["personal_debt"],
                            obj=obj,
                            fallback_org=fallback_org,
                            schema_name=schema_name,
                            payer=obj.customer_name or getattr(obj.party, "name", ""),
                            phone=obj.customer_phone,
                            title=f"پرداخت بدهی {obj.customer_name or getattr(obj.party, 'name', '')}",
                            needs_review=bool(obj.status in {"created", "pending"} and obj.verified_at and obj.reference_id),
                        ))

                if not type_filter or type_filter == "theft_report":
                    q = TheftReportPayment.all_objects.select_related("organization", "report")
                    search_q = None
                    if search:
                        search_q = (
                            Q(order_id__icontains=search) | Q(reference_id__icontains=search)
                            | Q(customer_name__icontains=search) | Q(customer_phone__icontains=search)
                            | Q(imei__icontains=search)
                        )
                    q = _apply_common_filters(q, cutoff=cutoff, status_filter=status_filter, gateway_filter=gateway_filter, organization_filter=organization_filter, search=search, search_q=search_q)
                    batch = list(q.order_by("-created_at")[:401])
                    source_truncated = source_truncated or len(batch) > 400
                    items = batch[:400]
                    for obj in items:
                        needs_reconcile = bool(
                            obj.reconciliation_required
                            or (obj.status in {"created", "pending"} and obj.verified_at and not obj.report_id)
                        )
                        rows.append(_base_row(
                            source="theft_report",
                            source_label=TYPE_LABELS["theft_report"],
                            obj=obj,
                            fallback_org=fallback_org,
                            schema_name=schema_name,
                            payer=obj.customer_name,
                            phone=obj.customer_phone,
                            title=f"ثبت سرقت IMEI {obj.imei}",
                            can_reconcile=needs_reconcile,
                        ))
        except Exception as exc:
            schema_errors.append({"organization": fallback_org.name, "schema": schema_name, "error": str(exc)[:300]})

    rows.sort(key=lambda item: item.get("created_at") or now, reverse=True)
    truncated = source_truncated or len(rows) > limit
    visible_rows = rows[:limit]
    paid_rows = [row for row in visible_rows if row["status"] == "paid"]
    pending_rows = [row for row in visible_rows if row["status"] in {"pending", "created"}]
    failed_rows = [row for row in visible_rows if row["status"] in {"failed", "canceled", "expired"}]
    review_rows = [row for row in visible_rows if row["needs_review"]]
    attempted = len(paid_rows) + len(failed_rows)
    summary = {
        "count": len(visible_rows),
        "total": sum((row["amount"] for row in visible_rows), Decimal("0")),
        "paid_count": len(paid_rows),
        "paid_total": sum((row["amount"] for row in paid_rows), Decimal("0")),
        "pending_count": len(pending_rows),
        "failed_count": len(failed_rows),
        "review_count": len(review_rows),
        "success_rate": round(len(paid_rows) * 100 / attempted, 1) if attempted else 0,
    }

    # Operational slices for the superadmin payment cockpit.  These are
    # calculated from the same filtered rows as the table so KPIs never
    # disagree with the list the operator is looking at.
    by_type = defaultdict(lambda: {"count": 0, "paid_count": 0, "total": Decimal("0"), "paid_total": Decimal("0")})
    by_gateway = defaultdict(lambda: {"count": 0, "paid_count": 0, "failed_count": 0, "paid_total": Decimal("0")})
    by_org = defaultdict(lambda: {"count": 0, "paid_count": 0, "paid_total": Decimal("0")})
    daily = defaultdict(lambda: {"count": 0, "paid_count": 0, "paid_total": Decimal("0")})
    for row in visible_rows:
        source_bucket = by_type[row["source"]]
        source_bucket["count"] += 1
        source_bucket["total"] += row["amount"]
        gateway_key = row["gateway"] or "-"
        gateway_bucket = by_gateway[gateway_key]
        gateway_bucket["count"] += 1
        org_bucket = by_org[row["organization"]]
        org_bucket["count"] += 1
        created = row.get("created_at")
        day_key = timezone.localtime(created).date().isoformat() if created else ""
        if day_key:
            daily[day_key]["count"] += 1
        if row["status"] == "paid":
            source_bucket["paid_count"] += 1
            source_bucket["paid_total"] += row["amount"]
            gateway_bucket["paid_count"] += 1
            gateway_bucket["paid_total"] += row["amount"]
            org_bucket["paid_count"] += 1
            org_bucket["paid_total"] += row["amount"]
            if day_key:
                daily[day_key]["paid_count"] += 1
                daily[day_key]["paid_total"] += row["amount"]
        elif row["status"] in {"failed", "canceled", "expired"}:
            gateway_bucket["failed_count"] += 1

    type_breakdown = [
        {"code": code, "label": TYPE_LABELS.get(code, code), **values}
        for code, values in sorted(by_type.items(), key=lambda item: item[1]["paid_total"], reverse=True)
    ]
    gateway_breakdown = []
    for gateway, values in sorted(by_gateway.items(), key=lambda item: item[1]["count"], reverse=True):
        attempted_gateway = values["paid_count"] + values["failed_count"]
        gateway_breakdown.append({
            "gateway": gateway,
            **values,
            "success_rate": round(values["paid_count"] * 100 / attempted_gateway, 1) if attempted_gateway else 0,
        })
    organization_breakdown = [
        {"organization": name, **values}
        for name, values in sorted(by_org.items(), key=lambda item: item[1]["paid_total"], reverse=True)[:8]
    ]
    trend = [{"date": key, **daily[key]} for key in sorted(daily)[-14:]]
    max_daily_paid = max((item["paid_total"] for item in trend), default=Decimal("0"))
    for item in trend:
        item["height_percent"] = int((item["paid_total"] * 100 / max_daily_paid)) if max_daily_paid else 0

    report = {
        "rows": visible_rows,
        "summary": summary,
        "type_breakdown": type_breakdown,
        "gateway_breakdown": gateway_breakdown,
        "organization_breakdown": organization_breakdown,
        "payment_trend": trend,
        "organizations": organizations,
        "schema_errors": schema_errors,
        "truncated": truncated,
        "period_days": period_days,
    }
    try:
        cache.set(cache_key, report, 30)
    except Exception:
        pass
    return report
