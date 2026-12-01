"""Bounded cross-tenant payment row retrieval using batched PostgreSQL UNIONs."""
from itertools import chain
from django.conf import settings
from django.db import connection
from billing.models import AccountParty, PaymentTransaction, PersonalPaymentTransaction
from customers.models import Customer
from devices.models import Device
from repairs.models import Repair, TheftReportPayment
from .cross_tenant_metrics import _eligible_organizations, _qualified


def _run(branches, batch_size=40):
    rows, errors = [], []
    def run_batch(items):
        if not items:
            return
        try:
            connection.close_if_unusable_or_obsolete()
            connection.ensure_connection()
            sql = " UNION ALL ".join(x[0] for x in items)
            params = list(chain.from_iterable(x[1] for x in items))
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
                names = [x.name for x in cursor.description]
                rows.extend(dict(zip(names, row)) for row in cursor.fetchall())
        except Exception as exc:
            if len(items) == 1:
                errors.append({"organization": items[0][2].name, "schema": items[0][2].schema_name, "error": type(exc).__name__})
                try:
                    connection.close()
                    connection.ensure_connection()
                except Exception:
                    pass
            else:
                mid = len(items)//2
                run_batch(items[:mid])
                run_batch(items[mid:])
    for start in range(0, len(branches), batch_size):
        batch=branches[start:start+batch_size]
        outer_limit=max(int(batch[0][3]),1)
        union=" UNION ALL ".join(x[0] for x in batch)
        params=list(chain.from_iterable(x[1] for x in batch))
        sql=f"SELECT * FROM ({union}) AS candidates ORDER BY created_at DESC NULLS LAST,id DESC LIMIT %s"
        # Retain only the newest global slice from each 40-tenant batch.
        try:
            connection.close_if_unusable_or_obsolete()
            connection.ensure_connection()
            with connection.cursor() as cursor:
                cursor.execute(sql,params+[outer_limit])
                names=[x.name for x in cursor.description]
                rows.extend(dict(zip(names,row)) for row in cursor.fetchall())
        except Exception:
            # Retry smaller unions to isolate a migrated/inaccessible tenant.
            run_batch(batch)
    return rows,errors


def collect_tenant_payment_rows(organizations, *, cutoff=None, status_filter="", type_filter="", gateway_filter="", organization_filter=None, search="", limit=1500):
    if connection.vendor!="postgresql" or not getattr(settings,"ENABLE_DJANGO_TENANTS",False):
        raise NotImplementedError("PostgreSQL tenant schemas required")
    models_by_source={
        "repair":(PaymentTransaction,Repair,Device,Customer),
        "personal":(PersonalPaymentTransaction,AccountParty),
        "theft":(TheftReportPayment,),
    }
    source_names=[]
    if not type_filter or type_filter in {"repair_invoice","pickup_fee"}: source_names.append("repair")
    if not type_filter or type_filter=="personal_debt": source_names.append("personal")
    if not type_filter or type_filter=="theft_report": source_names.append("theft")
    all_rows,all_errors=[],[]
    truncated=False
    limit_each=int(limit)+1
    for source in source_names:
        models=models_by_source[source]
        eligible,missing=_eligible_organizations(organizations,models)
        if missing:
            all_errors.append({"organization":"","schema":"","error":f"{missing} tenant schema(s) missing payment tables"})
        branches=[]
        for org in eligible:
            pm=models[0]
            pt=_qualified(org.schema_name,pm)
            org_id=int(organization_filter or org.pk)
            where=["p.organization_id=%s"]
            params=[org_id]
            if cutoff is not None: where.append("p.created_at >= %s"); params.append(cutoff)
            if status_filter:
                accepted=[status_filter,"created"] if status_filter=="pending" else [status_filter]
                where.append("p.status = ANY(%s)"); params.append(accepted)
            if gateway_filter: where.append("p.gateway_code=%s"); params.append(gateway_filter)
            joins=""
            repair_code="''::text"
            customer_name="''::text"
            customer_phone="''::text"
            imei="''::text"
            notification_error="''::text"
            callback_attempts="0::integer"
            last_callback="NULL::timestamptz"
            can_reconcile="FALSE"
            purpose="''::text"
            if source=="repair":
                rt,dt,ct=(_qualified(org.schema_name,m) for m in (Repair,Device,Customer))
                joins=f" LEFT JOIN {rt} r ON r.id=p.repair_id LEFT JOIN {dt} d ON d.id=r.device_id LEFT JOIN {ct} c ON c.id=d.customer_id"
                repair_code="COALESCE(r.code,'')"
                customer_name="COALESCE(c.name,'')"
                customer_phone="COALESCE(c.phone,'')"
                purpose="p.purpose"
                if type_filter: where.append("p.purpose=%s"); params.append("pickup_fee" if type_filter=="pickup_fee" else "invoice")
                if search:
                    pat="%"+search.replace("%","\\%").replace("_","\\_")+"%"
                    where.append("(p.order_id ILIKE %s OR p.reference_id ILIKE %s OR COALESCE(r.code,'') ILIKE %s OR COALESCE(c.name,'') ILIKE %s OR COALESCE(c.phone,'') ILIKE %s)")
                    params.extend([pat]*5)
            elif source=="personal":
                at=_qualified(org.schema_name,AccountParty)
                joins=f" LEFT JOIN {at} a ON a.id=p.party_id"
                customer_name="COALESCE(NULLIF(p.customer_name,''),a.name,'')"
                customer_phone="COALESCE(p.customer_phone,'')"
                notification_error="COALESCE(p.notification_error,'')"
                if search:
                    pat="%"+search.replace("%","\\%").replace("_","\\_")+"%"
                    where.append("(p.order_id ILIKE %s OR p.reference_id ILIKE %s OR COALESCE(p.customer_name,'') ILIKE %s OR COALESCE(p.customer_phone,'') ILIKE %s OR COALESCE(a.name,'') ILIKE %s)")
                    params.extend([pat]*5)
            else:
                customer_name="COALESCE(p.customer_name,'')"
                customer_phone="COALESCE(p.customer_phone,'')"
                imei="COALESCE(p.imei,'')"
                notification_error="COALESCE(p.notification_error,'')"
                callback_attempts="COALESCE(p.callback_attempts,0)"
                last_callback="p.last_callback_at"
                can_reconcile="(p.reconciliation_required OR (p.status IN ('created','pending') AND p.verified_at IS NOT NULL AND p.report_id IS NULL))"
                if search:
                    pat="%"+search.replace("%","\\%").replace("_","\\_")+"%"
                    where.append("(p.order_id ILIKE %s OR p.reference_id ILIKE %s OR COALESCE(p.customer_name,'') ILIKE %s OR COALESCE(p.customer_phone,'') ILIKE %s OR COALESCE(p.imei,'') ILIKE %s)")
                    params.extend([pat]*5)
            source_sql=("CASE WHEN p.purpose='pickup_fee' THEN 'pickup_fee' ELSE 'repair_invoice' END" if source=="repair" else ("'personal_debt'" if source=="personal" else "'theft_report'"))
            select=f"""SELECT {source_sql}::text AS source_code,p.id,p.organization_id,p.public_id::text AS public_id,
                p.amount_toman,p.order_id,p.status,p.gateway_code,p.reference_id,p.card_pan,p.created_at,p.paid_at,
                p.failure_message,p.verified_at,{notification_error} AS notification_error,
                {callback_attempts} AS callback_attempts,{last_callback} AS last_callback_at,
                {can_reconcile} AS can_reconcile,{repair_code} AS repair_code,{customer_name} AS customer_name,
                {customer_phone} AS customer_phone,{imei} AS imei,{purpose} AS purpose,
                %s::text AS schema_name
                FROM {pt} p{joins} WHERE {" AND ".join(where)}
                ORDER BY p.created_at DESC NULLS LAST,p.id DESC LIMIT %s"""
            branch_params=[org.schema_name]+params+[limit_each]
            branches.append((f"SELECT * FROM ({select}) AS tenant_payment_row",branch_params,org,limit_each))
        source_rows,source_errors=_run(branches)
        source_rows.sort(key=lambda r:(r.get("created_at") is not None,r.get("created_at"),r.get("id") or 0),reverse=True)
        if len(source_rows)>int(limit): truncated=True
        all_rows.extend(source_rows[:int(limit)])
        all_errors.extend(source_errors)
    all_rows.sort(key=lambda r:(r.get("created_at") is not None,r.get("created_at"),r.get("id") or 0),reverse=True)
    return all_rows,all_errors,truncated
