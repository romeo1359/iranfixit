"""Fast read-only PostgreSQL aggregates across tenant schemas.

The platform dashboard must not switch Django's search_path and execute dozens
of ORM queries for every tenant. These helpers build one UNION query over the
validated schema names and return only aggregate, non-PII metrics.
"""

from __future__ import annotations

import json
from itertools import chain

from django.conf import settings
from django.db import connection

from repairs.models import (
    OnlineRepairLead,
    OnlineRepairOffer,
    PartOffer,
    PartRequest,
    PartRequestChatMessage,
    Repair,
    RepairNotification,
    RepairIssueCost,
    WorkshopProfile,
)
from devices.models import Device, ImeiReport, ImeiTheftSighting
from customers.models import Customer


def _qualified(schema_name, model):
    quote = connection.ops.quote_name
    return f"{quote(schema_name)}.{quote(model._meta.db_table)}"


def _rows_as_dicts(cursor):
    columns = [column.name for column in cursor.description]
    rows = []
    for values in cursor.fetchall():
        row = dict(zip(columns, values))
        for key in ("top_parts", "daily_counts", "status_counts", "brand_issue_counts", "reception_city_counts"):
            value = row.get(key)
            if isinstance(value, str):
                try:
                    row[key] = json.loads(value)
                except json.JSONDecodeError:
                    row[key] = {}
        rows.append(row)
    return rows


def _execute_union_batches(branches, param_groups, batch_size=40):
    """Bound planning memory and relation locks on small PostgreSQL servers."""
    results = []
    for start in range(0, len(branches), batch_size):
        sql_batch = branches[start:start + batch_size]
        params = list(chain.from_iterable(param_groups[start:start + batch_size]))
        with connection.cursor() as cursor:
            cursor.execute(" UNION ALL ".join(sql_batch), params)
            results.extend(_rows_as_dicts(cursor))
    return results


def _eligible_organizations(organizations, models):
    rows = list(organizations)
    if connection.vendor != "postgresql" or not getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        return rows, 0
    required_tables = {model._meta.db_table for model in models}
    schema_names = [row.schema_name for row in rows if row.schema_name]
    if not schema_names:
        return [], 0
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT table_schema, table_name FROM information_schema.tables "
            "WHERE table_schema = ANY(%s) AND table_name = ANY(%s)",
            [schema_names, list(required_tables)],
        )
        present = {}
        for schema_name, table_name in cursor.fetchall():
            present.setdefault(schema_name, set()).add(table_name)
    eligible = [row for row in rows if present.get(row.schema_name, set()) >= required_tables]
    return eligible, len(rows) - len(eligible)


def platform_part_market_rows(organizations):
    models = (PartRequest, PartOffer, PartRequestChatMessage)
    eligible, missing_count = _eligible_organizations(organizations, models)
    if not eligible:
        return [], missing_count
    branches = []
    param_groups = []
    for organization in eligible:
        request_table = _qualified(organization.schema_name, PartRequest)
        offer_table = _qualified(organization.schema_name, PartOffer)
        chat_table = _qualified(organization.schema_name, PartRequestChatMessage)
        organization_id = int(organization.pk)
        branches.append(
            f"""
            SELECT %s::bigint AS organization_id,
              (SELECT COUNT(*) FROM {request_table} r WHERE r.organization_id=%s)::bigint AS request_count,
              (SELECT COUNT(*) FROM {request_table} r WHERE r.organization_id=%s AND r.status IN ('open','quoted'))::bigint AS open_request_count,
              (SELECT COUNT(*) FROM {offer_table} o WHERE o.organization_id=%s)::bigint AS offer_count,
              (SELECT COUNT(*) FROM {chat_table} c WHERE c.organization_id=%s)::bigint AS chat_count,
              COALESCE((
                SELECT jsonb_object_agg(x.part_name, x.total) FROM (
                  SELECT r.part_name, COUNT(*)::bigint AS total
                  FROM {request_table} r
                  WHERE r.organization_id=%s AND r.part_name<>''
                  GROUP BY r.part_name ORDER BY total DESC LIMIT 8
                ) x
              ), '{{}}'::jsonb) AS top_parts
            """
        )
        param_groups.append([organization_id] * 6)
    return _execute_union_batches(branches, param_groups), missing_count


def platform_operational_rows(
    organizations,
    *,
    now,
    since_day,
    since_three_days,
    today,
    yesterday,
    previous_month_start,
    previous_month_end,
    month_start,
    chart_start,
):
    models = (
        Repair,
        OnlineRepairLead,
        OnlineRepairOffer,
        RepairNotification,
        RepairIssueCost,
        Device,
        PartRequestChatMessage,
        ImeiReport,
        ImeiTheftSighting,
        WorkshopProfile,
        Customer,
    )
    eligible, missing_count = _eligible_organizations(organizations, models)
    if not eligible:
        return [], missing_count
    branches = []
    param_groups = []
    open_statuses = ["received", "waiting_coordination", "waiting_part", "checking", "repairing", "done"]
    timezone_name = settings.TIME_ZONE
    for organization in eligible:
        repair_table = _qualified(organization.schema_name, Repair)
        online_table = _qualified(organization.schema_name, OnlineRepairLead)
        offer_table = _qualified(organization.schema_name, OnlineRepairOffer)
        notification_table = _qualified(organization.schema_name, RepairNotification)
        issue_cost_table = _qualified(organization.schema_name, RepairIssueCost)
        device_table = _qualified(organization.schema_name, Device)
        chat_table = _qualified(organization.schema_name, PartRequestChatMessage)
        imei_report_table = _qualified(organization.schema_name, ImeiReport)
        theft_sighting_table = _qualified(organization.schema_name, ImeiTheftSighting)
        workshop_profile_table = _qualified(organization.schema_name, WorkshopProfile)
        customer_table = _qualified(organization.schema_name, Customer)
        organization_id = int(organization.pk)
        branches.append(
            f"""
            SELECT %s::bigint AS organization_id,
              COALESCE(
                NULLIF(BTRIM(%s), ''),
                (SELECT NULLIF(BTRIM(w.city), '')
                 FROM {workshop_profile_table} w
                 WHERE (w.organization_id=%s OR w.organization_id IS NULL) AND BTRIM(w.city)<>''
                 ORDER BY (w.organization_id=%s) DESC, w.id LIMIT 1),
                ''
              ) AS workshop_city,
              COUNT(r.id)::bigint AS repair_total,
              COUNT(r.id) FILTER (WHERE r.status = ANY(%s))::bigint AS repair_open,
              COUNT(r.id) FILTER (WHERE r.created_at >= %s)::bigint AS repair_created_24h,
              COUNT(r.id) FILTER (WHERE (r.created_at AT TIME ZONE %s)::date = %s)::bigint AS repair_today,
              COUNT(r.id) FILTER (WHERE (r.created_at AT TIME ZONE %s)::date = %s)::bigint AS repair_yesterday,
              COUNT(r.id) FILTER (WHERE (r.created_at AT TIME ZONE %s)::date BETWEEN %s AND %s)::bigint AS repair_previous_month,
              COUNT(r.id) FILTER (WHERE (r.created_at AT TIME ZONE %s)::date >= %s)::bigint AS repair_month,
              COUNT(r.id) FILTER (WHERE (r.created_at AT TIME ZONE %s)::date >= %s AND r.repair_result='success')::bigint AS successful_month,
              COUNT(r.id) FILTER (WHERE (r.created_at AT TIME ZONE %s)::date >= %s AND r.repair_result='failed')::bigint AS failed_month,
              (SELECT COUNT(*) FROM {online_table} l WHERE l.organization_id=%s AND l.created_at >= %s)::bigint AS online_visible_3d,
              (SELECT COUNT(*) FROM {online_table} l WHERE l.organization_id=%s AND l.created_at >= %s AND l.status IN ('proposal_open','priced','customer_notified'))::bigint AS online_open,
              (SELECT COUNT(*) FROM {offer_table} o WHERE o.workshop_id=%s AND o.created_at >= %s)::bigint AS online_offers_3d,
              (SELECT COUNT(*) FROM {notification_table} n WHERE n.organization_id=%s AND n.channel='sms' AND n.delivery_status='queued')::bigint AS sms_queued,
              (SELECT COUNT(*) FROM {notification_table} n WHERE n.organization_id=%s AND n.channel='sms' AND n.delivery_status='failed')::bigint AS sms_failed,
              (SELECT COUNT(*) FROM {chat_table} c WHERE c.organization_id=%s AND c.created_at >= %s)::bigint AS chat_24h,
              ((SELECT COUNT(*) FROM {imei_report_table} i WHERE i.is_active=TRUE AND i.report_type='theft') +
               (SELECT COUNT(*) FROM {theft_sighting_table} s WHERE s.status='open'))::bigint AS active_stolen_count,
              COALESCE((SELECT jsonb_object_agg(x.day_key, x.total) FROM (
                SELECT to_char((d.created_at AT TIME ZONE %s)::date, 'YYYY-MM-DD') AS day_key, COUNT(*)::bigint AS total
                FROM {repair_table} d WHERE d.organization_id=%s AND (d.created_at AT TIME ZONE %s)::date >= %s
                GROUP BY day_key
              ) x), '{{}}'::jsonb) AS daily_counts,
              COALESCE((SELECT jsonb_object_agg(x.status, x.total) FROM (
                SELECT s.status, COUNT(*)::bigint AS total FROM {repair_table} s
                WHERE s.organization_id=%s GROUP BY s.status
              ) x), '{{}}'::jsonb) AS status_counts,
              COALESCE((SELECT jsonb_object_agg(x.city, x.total) FROM (
                SELECT BTRIM(c.city) AS city, COUNT(*)::bigint AS total
                FROM {repair_table} gr
                JOIN {device_table} gd ON gd.id=gr.device_id
                JOIN {customer_table} c ON c.id=gd.customer_id
                WHERE gr.organization_id=%s
                  AND (gr.created_at AT TIME ZONE %s)::date >= %s
                  AND BTRIM(COALESCE(c.city, '')) <> ''
                GROUP BY BTRIM(c.city)
              ) x), '{{}}'::jsonb) AS reception_city_counts,
              (SELECT COUNT(*)::bigint
               FROM {repair_table} gu
               JOIN {device_table} gud ON gud.id=gu.device_id
               LEFT JOIN {customer_table} guc ON guc.id=gud.customer_id
               WHERE gu.organization_id=%s
                 AND (gu.created_at AT TIME ZONE %s)::date >= %s
                 AND BTRIM(COALESCE(guc.city, '')) = '') AS unclassified_city_receptions,
              COALESCE((SELECT jsonb_object_agg(x.brand, x.total) FROM (
                SELECT COALESCE(NULLIF(BTRIM(d.brand), ''), 'نامشخص') AS brand,
                       COUNT(i.id)::bigint AS total
                FROM {issue_cost_table} i
                JOIN {repair_table} ir ON ir.id=i.repair_id
                JOIN {device_table} d ON d.id=ir.device_id
                WHERE i.organization_id=%s
                GROUP BY brand
                UNION ALL
                SELECT COALESCE(NULLIF(BTRIM(d2.brand), ''), 'نامشخص') AS brand,
                       COUNT(r2.id)::bigint AS total
                FROM {repair_table} r2
                JOIN {device_table} d2 ON d2.id=r2.device_id
                WHERE r2.organization_id=%s
                  AND NOT EXISTS (SELECT 1 FROM {issue_cost_table} iz WHERE iz.organization_id=%s)
                GROUP BY brand
                ORDER BY total DESC LIMIT 8
              ) x), '{{}}'::jsonb) AS brand_issue_counts
            FROM {repair_table} r WHERE r.organization_id=%s
            """
        )
        param_groups.append([
            organization_id,
            organization.city or "",
            organization_id,
            organization_id,
            open_statuses,
            since_day,
            timezone_name,
            today,
            timezone_name,
            yesterday,
            timezone_name,
            previous_month_start,
            previous_month_end,
            timezone_name,
            month_start,
            timezone_name,
            month_start,
            timezone_name,
            month_start,
            organization_id,
            since_three_days,
            organization_id,
            since_three_days,
            organization_id,
            since_three_days,
            organization_id,
            organization_id,
            organization_id,
            since_day,
            timezone_name,
            organization_id,
            timezone_name,
            chart_start,
            organization_id,
            organization_id,
            timezone_name,
            month_start,
            organization_id,
            timezone_name,
            month_start,
            organization_id,
            organization_id,
            organization_id,
            organization_id,
        ])
    return _execute_union_batches(branches, param_groups), missing_count


def _sms_filter_sql(*, status_filter="", template_filter="", search=""):
    clauses = []
    params = []
    if status_filter:
        clauses.append("n.delivery_status = %s")
        params.append(status_filter)
    if template_filter:
        clauses.append("(n.template_code ILIKE %s OR n.pattern_code ILIKE %s)")
        needle = f"%{template_filter}%"
        params.extend([needle, needle])
    if search:
        clauses.append(
            "(n.recipient ILIKE %s OR n.message ILIKE %s OR "
            "n.error_message ILIKE %s OR COALESCE(r.code, '') ILIKE %s)"
        )
        needle = f"%{search}%"
        params.extend([needle] * 4)
    return (" AND " + " AND ".join(clauses)) if clauses else "", params


def platform_sms_summary_rows(
    organizations, *, status_filter="", template_filter="", search=""
):
    """Return exact SMS counters using batched cross-schema SQL.

    This replaces several ORM queries for every tenant on the platform SMS
    report.  On installations with hundreds of tenants that difference is the
    difference between a sub-second aggregate and a multi-minute page load.
    """
    # Resolve customer names inside the same tenant schema only.
    required_models = (RepairNotification, Repair) if search else (RepairNotification,)
    eligible, missing_count = _eligible_organizations(organizations, required_models)
    branches = []
    param_groups = []
    filter_sql, filter_params = _sms_filter_sql(
        status_filter=status_filter,
        template_filter=template_filter,
        search=search,
    )
    for organization in eligible:
        notification_table = _qualified(organization.schema_name, RepairNotification)
        repair_join = ""
        if search:
            repair_table = _qualified(organization.schema_name, Repair)
            repair_join = f"LEFT JOIN {repair_table} r ON r.id=n.repair_id"
        organization_id = int(organization.pk)
        branches.append(
            f"""
            SELECT %s::bigint AS organization_id,
              COUNT(n.id)::bigint AS total,
              COUNT(n.id) FILTER (WHERE n.delivery_status='sent')::bigint AS sent,
              COUNT(n.id) FILTER (WHERE n.delivery_status='failed')::bigint AS failed,
              COUNT(n.id) FILTER (WHERE n.delivery_status IN ('queued','submitted'))::bigint AS queued,
              COALESCE(SUM(n.provider_cost_toman), 0)::numeric AS provider_cost_total,
              COALESCE(SUM(n.wallet_charged_toman), 0)::numeric AS wallet_charged_total,
              COALESCE(SUM(n.wallet_refunded_toman), 0)::numeric AS wallet_refunded_total,
              COUNT(n.id) FILTER (WHERE TRUE {filter_sql})::bigint AS filtered_count
            FROM {notification_table} n
            {repair_join}
            WHERE n.organization_id=%s AND n.channel='sms'
            """
        )
        param_groups.append([organization_id, *filter_params, organization_id])
    if not branches:
        return [], missing_count
    return _execute_union_batches(branches, param_groups), missing_count


def platform_sms_page_rows(
    organizations,
    *,
    page=1,
    page_size=30,
    status_filter="",
    template_filter="",
    search="",
):
    """Read one global page of recent SMS rows without schema switching.

    Each tenant branch is bounded to the requested global offset before the
    cross-tenant merge. This prevents a report page from sorting every SMS row
    in every workspace when only the latest 30 records are needed.
    """
    required_models = (RepairNotification, Repair, Device, Customer)
    eligible, missing_count = _eligible_organizations(organizations, required_models)
    page = max(int(page or 1), 1)
    page_size = max(int(page_size or 30), 1)
    required = page * page_size
    filter_sql, filter_params = _sms_filter_sql(
        status_filter=status_filter,
        template_filter=template_filter,
        search=search,
    )
    batches = []
    # Keep UNION plans modest. Hundreds of tenant branches in one query make
    # PostgreSQL spend more time planning the report than returning its rows.
    organization_by_id = {int(org.pk): org for org in eligible}
    for start in range(0, len(eligible), 40):
        batch = eligible[start:start + 40]
        branches = []
        params = []
        for organization in batch:
            notification_table = _qualified(organization.schema_name, RepairNotification)
            repair_table = _qualified(organization.schema_name, Repair)
            repair_join = f"LEFT JOIN {repair_table} r ON r.id=n.repair_id" if search else ""
            repair_code = "''"
            if search:
                repair_code = "COALESCE(r.code, '')"
            branches.append(
                f"""(
                SELECT %s::bigint AS organization_id,
                  n.id, n.recipient, n.message, n.delivery_status, n.template_code,
                  n.pattern_code, n.error_message, n.created_at,
                  n.provider_message_id,
                  n.provider_cost_toman, n.wallet_charged_toman, n.wallet_refunded_toman,
                  n.wallet_balance_before_toman, n.wallet_balance_after_toman,
                  n.provider_status_checked_at,
                  {repair_code} AS repair_code
                FROM {notification_table} n
                {repair_join}
                WHERE n.organization_id=%s AND n.channel='sms' {filter_sql}
                ORDER BY n.created_at DESC
                LIMIT %s
                )"""
            )
            params.extend([int(organization.pk), int(organization.pk), *filter_params, required])
        if not branches:
            continue
        sql = (
            "SELECT * FROM (" + " UNION ALL ".join(branches) +
            ") platform_sms ORDER BY created_at DESC LIMIT %s"
        )
        params.append(required)
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            batches.extend(_rows_as_dicts(cursor))
    batches.sort(key=lambda row: row["created_at"], reverse=True)
    offset = (page - 1) * page_size
    page_rows = batches[offset:offset + page_size]

    # Customer names are needed only for the final visible page. Joining the
    # customer/device tables for every candidate row across all tenants was a
    # major source of latency on large installations.
    selected_ids = {}
    for row in page_rows:
        selected_ids.setdefault(int(row["organization_id"]), []).append(int(row["id"]))
    name_branches = []
    name_params = []
    for organization_id, notification_ids in selected_ids.items():
        organization = organization_by_id.get(organization_id)
        if not organization:
            continue
        notification_table = _qualified(organization.schema_name, RepairNotification)
        repair_table = _qualified(organization.schema_name, Repair)
        device_table = _qualified(organization.schema_name, Device)
        customer_table = _qualified(organization.schema_name, Customer)
        placeholders = ",".join(["%s"] * len(notification_ids))
        name_branches.append(
            f"""(
            SELECT %s::bigint AS organization_id, n.id,
              COALESCE(c.name, '') AS recipient_name
            FROM {notification_table} n
            LEFT JOIN {repair_table} r ON r.id=n.repair_id
            LEFT JOIN {device_table} d ON d.id=r.device_id
            LEFT JOIN {customer_table} c ON c.id=d.customer_id
            WHERE n.organization_id=%s AND n.id IN ({placeholders})
            )"""
        )
        name_params.extend([organization_id, organization_id, *notification_ids])
    customer_names = {}
    if name_branches:
        with connection.cursor() as cursor:
            cursor.execute(" UNION ALL ".join(name_branches), name_params)
            for organization_id, notification_id, name in cursor.fetchall():
                customer_names[(int(organization_id), int(notification_id))] = name or ""
    for row in page_rows:
        row["recipient_name"] = customer_names.get(
            (int(row["organization_id"]), int(row["id"])), ""
        )
    return page_rows, missing_count
