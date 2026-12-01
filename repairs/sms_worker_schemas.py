"""Cheap discovery of tenant schemas that actually contain pending SMS work."""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.db import connection


SMS_TABLES_CACHE_KEY = "iranfixit:sms-worker:ready-schemas:v1"
PENDING_SCHEMAS_CACHE_PREFIX = "iranfixit:sms-worker:pending-schemas:v1"


def sms_capable_schemas() -> list[str]:
    """Return schemas containing both SMS settings and notification tables.

    Legacy imports can create an Organization before its operational schema is
    provisioned.  Reading PostgreSQL's catalogue once is much cheaper than
    raising hundreds of UndefinedTable errors every ten seconds.
    """
    if not getattr(settings, "ENABLE_DJANGO_TENANTS", False) or connection.vendor != "postgresql":
        return [getattr(connection, "schema_name", "") or "public"]
    cached = cache.get(SMS_TABLES_CACHE_KEY)
    if cached is not None:
        return list(cached)
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT table_schema
            FROM information_schema.tables
            WHERE table_name IN ('repairs_smsprovidersetting', 'repairs_repairnotification')
            GROUP BY table_schema
            HAVING COUNT(DISTINCT table_name) = 2
            ORDER BY table_schema
            """
        )
        schemas = [row[0] for row in cursor.fetchall()]
    cache.set(SMS_TABLES_CACHE_KEY, schemas, 300)
    return schemas


def schemas_with_pending_rows(schemas: list[str], *, reconciliation: bool = False) -> list[str]:
    """Find non-empty queues with a few bounded UNION queries.

    Batches intentionally stay small so PostgreSQL does not exceed
    ``max_locks_per_transaction`` on installations with hundreds of tenants.
    """
    if connection.vendor != "postgresql" or len(schemas) <= 1:
        return schemas
    cache_key = f"{PENDING_SCHEMAS_CACHE_PREFIX}:{'reconcile' if reconciliation else 'queue'}"
    cached = cache.get(cache_key)
    if cached is not None:
        return [schema for schema in cached if schema in schemas]
    predicate = (
        "channel = 'sms' AND provider_message_id <> '' "
        "AND created_at >= NOW() - INTERVAL '2 days' "
        "AND sent_at <= NOW() - INTERVAL '30 seconds' "
        "AND ("
        "(delivery_status = 'submitted' AND (provider_status_checked_at IS NULL OR provider_status_checked_at <= NOW() - INTERVAL '30 seconds')) "
        "OR (delivery_status = 'failed' AND (provider_status_checked_at IS NULL OR provider_status_checked_at <= NOW() - INTERVAL '5 minutes')) "
        "OR (delivery_status = 'sent' AND wallet_charged_at IS NULL)"
        ")"
        if reconciliation
        else "channel = 'sms' AND delivery_status = 'queued' AND is_sent = FALSE"
    )
    found: list[str] = []
    quote = connection.ops.quote_name
    for start in range(0, len(schemas), 40):
        batch = schemas[start : start + 40]
        statements = []
        params = []
        for schema_name in batch:
            table = f"{quote(schema_name)}.{quote('repairs_repairnotification')}"
            statements.append(
                f"SELECT %s AS schema_name WHERE EXISTS "
                f"(SELECT 1 FROM {table} WHERE {predicate} LIMIT 1)"
            )
            params.append(schema_name)
        with connection.cursor() as cursor:
            cursor.execute(" UNION ALL ".join(statements), params)
            found.extend(row[0] for row in cursor.fetchall())
    # Empty queues are the overwhelmingly common case.  Keep that result long
    # enough to avoid re-reading hundreds of tenant tables on every worker pass;
    # active queues retain the short polling interval so delivery is not delayed.
    cache.set(cache_key, found, 30 if found else 300)
    return found
