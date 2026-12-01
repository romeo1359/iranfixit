"""Read-only tenant-isolated customer report."""
from itertools import chain
from django.conf import settings
from django.db import connection
from customers.models import Customer
from devices.models import Device
from repairs.models import Repair, WorkshopProfile
from .cross_tenant_metrics import _eligible_organizations, _qualified

def collect_customer_report_rows(organizations, *, phone="", brand="", model="", gender="", province="", city=""):
    if connection.vendor != "postgresql" or not getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        raise NotImplementedError("PostgreSQL tenant schemas required")
    eligible, missing = _eligible_organizations(organizations, (Customer, Device, Repair))
    branches, groups = [], []
    def like(value): return f"%{value}%"
    def norm(value): return " ".join(str(value or "").casefold().split())
    for organization in eligible:
        wp=str(getattr(organization,"province","") or "").strip()
        wc=str(getattr(organization,"city","") or "").strip()
        try:
            profile=_qualified(organization.schema_name,WorkshopProfile)
            with connection.cursor() as cur:
                cur.execute(f"SELECT province,city FROM {profile} WHERE organization_id=%s OR organization_id IS NULL ORDER BY (organization_id=%s) DESC,id LIMIT 1",[int(organization.pk),int(organization.pk)])
                loc=cur.fetchone()
            if loc:
                wp=wp or str(loc[0] or "").strip();wc=wc or str(loc[1] or "").strip()
        except Exception: pass
        if province and norm(province) not in norm(wp): continue
        if city and norm(city) not in norm(wc): continue
        ct,dt,rt=(_qualified(organization.schema_name,m) for m in (Customer,Device,Repair))
        where=["c.organization_id=%s","r.organization_id=%s","BTRIM(COALESCE(c.phone,''))<>''"]
        params=[wp,wc,int(organization.pk),int(organization.pk)]
        if phone: where.append("translate(regexp_replace(c.phone, '[^0-9۰-۹٠-٩]', '', 'g'), '۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789') ILIKE %s");params.append(like(phone))
        if brand: where.append("COALESCE(d.brand,'') ILIKE %s");params.append(like(brand))
        if model: where.append("CONCAT_WS(' ',d.marketing_name,d.model) ILIKE %s");params.append(like(model))
        if gender: where.append("c.gender=%s");params.append(gender)
        branches.append(f"""SELECT c.phone,c.gender,%s AS province,%s AS city,c.is_colleague,
            CASE WHEN c.is_colleague THEN '' ELSE COALESCE(STRING_AGG(DISTINCT NULLIF(BTRIM(d.brand),''),'، '),'') END AS brands,
            CASE WHEN c.is_colleague THEN '' ELSE COALESCE(STRING_AGG(DISTINCT NULLIF(BTRIM(CONCAT_WS(' ',NULLIF(d.marketing_name,''),NULLIF(d.model,''))),''),'، '),'') END AS models,
            COUNT(DISTINCT r.id)::bigint AS repair_count, MAX(r.created_at) AS latest_activity FROM {ct} c JOIN {dt} d ON d.customer_id=c.id AND d.organization_id=c.organization_id
            JOIN {rt} r ON r.device_id=d.id AND r.organization_id=c.organization_id WHERE {' AND '.join(where)}
            GROUP BY c.id,c.phone,c.gender,c.is_colleague""")
        groups.append(params)
    rows=[];errors=0
    def run(batch,args):
        nonlocal errors
        try:
            with connection.cursor() as cur:
                cur.execute(" UNION ALL ".join(batch),list(chain.from_iterable(args)))
                names=[x.name for x in cur.description];rows.extend(dict(zip(names,r)) for r in cur.fetchall())
        except Exception:
            if len(batch)==1:
                errors+=1
                try:connection.close();connection.ensure_connection()
                except Exception:pass
            else:
                n=len(batch)//2;run(batch[:n],args[:n]);run(batch[n:],args[n:])
    for i in range(0,len(branches),35):run(branches[i:i+35],groups[i:i+35])
    return rows,missing+errors
