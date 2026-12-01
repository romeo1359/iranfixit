"""Fast batched cross-tenant admission reporting for the platform console."""
from itertools import chain
from django.conf import settings
from django.db import connection
from repairs.models import Repair
from devices.models import Device
from customers.models import Customer
from .cross_tenant_metrics import _eligible_organizations, _qualified


def collect_system_repair_rows(organizations, *, query="", query_digits="", start_date=None, end_date=None, status="", result="", per_tenant_limit=40):
    if connection.vendor != "postgresql" or not getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        raise NotImplementedError("PostgreSQL tenant schemas required")
    eligible, missing = _eligible_organizations(organizations, (Repair, Device, Customer))
    branches = []
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    search = f"%{escaped}%" if query else ""
    digits = f"%{query_digits}%" if query_digits else ""
    for org in eligible:
        rt, dt, ct = (_qualified(org.schema_name, m) for m in (Repair, Device, Customer))
        where = ["r.organization_id=%s"]
        p = [int(org.pk)]
        if start_date:
            where.append("r.created_at >= %s")
            p.append(start_date)
        if end_date:
            where.append("r.created_at < %s")
            p.append(end_date)
        if query:
            clause = "(COALESCE(r.code,'') ILIKE %s OR COALESCE(d.brand,'') ILIKE %s OR COALESCE(d.model,'') ILIKE %s OR COALESCE(d.marketing_name,'') ILIKE %s OR COALESCE(c.name,'') ILIKE %s"
            p.extend([search] * 5)
            if query_digits:
                clause += " OR COALESCE(d.imei,'') ILIKE %s OR COALESCE(c.phone,'') ILIKE %s"
                p.extend([digits, digits])
            where.append(clause + ")")
        match_clauses, match_params = [], []
        row_clauses, row_params = [], []
        if status:
            match_clauses.append("status=%s")
            match_params.append(status)
            row_clauses.append("status=%s")
            row_params.append(status)
        if result:
            match_clauses.append("repair_result=%s")
            match_params.append(result)
            row_clauses.append("repair_result=%s")
            row_params.append(result)
        match_sql = " AND ".join(match_clauses) or "TRUE"
        row_sql = ("WHERE " + " AND ".join(row_clauses)) if row_clauses else ""
        sql = f"""
        WITH base AS MATERIALIZED (
          SELECT r.id,r.code,r.problem,r.status,r.repair_result,r.result_note,
                 r.estimated_customer_cost,r.estimated_workshop_cost,r.created_at,r.updated_at,r.delivered_at,
                 d.brand,d.model,d.marketing_name,d.imei,
                 c.name AS customer_name,c.phone AS customer_phone,c.city AS customer_city
          FROM {rt} r LEFT JOIN {dt} d ON d.id=r.device_id
          LEFT JOIN {ct} c ON c.id=d.customer_id WHERE {" AND ".join(where)}
        )
        SELECT %s::bigint AS organization_id,%s::text AS organization_name,%s::text AS organization_city,
          COUNT(*)::bigint AS total,
          COUNT(*) FILTER (WHERE status NOT IN ('delivered','returned'))::bigint AS open_count,
          COUNT(*) FILTER (WHERE repair_result='success')::bigint AS success_count,
          COUNT(*) FILTER (WHERE repair_result='failed')::bigint AS failed_count,
          COUNT(*) FILTER (WHERE {match_sql})::bigint AS matched_total,
          COALESCE((SELECT jsonb_object_agg(z.k,z.n) FROM (SELECT COALESCE(status,'') k,COUNT(*)::bigint n FROM base GROUP BY COALESCE(status,'')) z),'{{}}'::jsonb) AS status_counts,
          COALESCE((SELECT jsonb_object_agg(z.k,z.n) FROM (SELECT COALESCE(repair_result,'') k,COUNT(*)::bigint n FROM base GROUP BY COALESCE(repair_result,'')) z),'{{}}'::jsonb) AS result_counts,
          COALESCE((SELECT jsonb_agg(to_jsonb(x)) FROM (
            SELECT id,code,problem,status,repair_result,result_note,estimated_customer_cost,estimated_workshop_cost,
                   created_at,updated_at,delivered_at,brand,model,marketing_name,imei,customer_name,customer_phone,customer_city
            FROM base {row_sql} ORDER BY created_at DESC,id DESC LIMIT %s
          ) x),'[]'::jsonb) AS report_rows
        FROM base
        """
        params = p + [int(org.pk), org.name, org.city or ""] + match_params + row_params + [per_tenant_limit]
        branches.append((sql, params, org))

    result_rows, errors = [], []
    def run(items):
        if not items:
            return
        try:
            connection.close_if_unusable_or_obsolete()
            connection.ensure_connection()
            with connection.cursor() as cursor:
                cursor.execute(" UNION ALL ".join(x[0] for x in items), list(chain.from_iterable(x[1] for x in items)))
                names = [x.name for x in cursor.description]
                result_rows.extend(dict(zip(names, row)) for row in cursor.fetchall())
        except Exception as exc:
            if len(items) == 1:
                errors.append(items[0][2].pk)
                try:
                    connection.close()
                    connection.ensure_connection()
                except Exception:
                    pass
            else:
                split = len(items)//2
                run(items[:split])
                run(items[split:])
    for start in range(0, len(branches), 35):
        run(branches[start:start+35])
    return result_rows, missing + len(errors)
