from django.db import connection
from django_tenants.utils import get_tenant_model

Tenant = get_tenant_model()
with connection.cursor() as cursor:
    cursor.execute("SELECT schema_name FROM information_schema.schemata")
    existing = {row[0] for row in cursor.fetchall()}
for statuses in (None, ["active", "trial"]):
    queryset = Tenant.objects.all() if statuses is None else Tenant.objects.filter(status__in=statuses)
    names = list(queryset.values_list("schema_name", flat=True))
    print("statuses:", statuses, "records:", len(names), "existing:", sum(n in existing for n in names),
          "missing:", sum(n not in existing for n in names))
active_names = list(Tenant.objects.filter(status__in=["active", "trial"]).values_list("schema_name", flat=True))
print("sample_existing_active_schemas:", [n for n in active_names if n in existing][:20])
