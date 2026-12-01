#!/usr/bin/env python3
"""IranFixit production diagnostics with optional redacted email delivery.

Run from the project root:
    python scripts/diagnose.py
    python scripts/diagnose.py --json --output diagnostics/latest.json
    python scripts/diagnose.py --email
"""

from __future__ import annotations

import argparse
import io
import json
import os
import platform
import re
import shutil
import socket
import sys
import tempfile
import traceback
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

SECRET_PATTERN = re.compile(
    r"(?i)(password|secret|token|api[_-]?key|authorization|cookie)(\s*[:=]\s*)([^\s,;]+)"
)


def redact(value: object) -> str:
    text = str(value or "")
    text = SECRET_PATTERN.sub(r"\1\2[REDACTED]", text)
    return re.sub(r"(?i)bearer\s+[a-z0-9._~+/-]+", "Bearer [REDACTED]", text)


def timed_check(name, fn, *, critical=True):
    started = perf_counter()
    try:
        detail = fn()
        return {
            "name": name,
            "status": "ok",
            "critical": critical,
            "duration_ms": round((perf_counter() - started) * 1000),
            "detail": redact(detail),
        }
    except Exception as exc:  # diagnostics must continue after individual failures
        return {
            "name": name,
            "status": "failed",
            "critical": critical,
            "duration_ms": round((perf_counter() - started) * 1000),
            "detail": redact(f"{type(exc).__name__}: {exc}"),
        }


def main():
    parser = argparse.ArgumentParser(description="IranFixit system diagnostics")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--output", help="also save the report to this path")
    parser.add_argument("--email", action="store_true", help="email report to DIAGNOSTIC_REPORT_EMAILS")
    args = parser.parse_args()

    import django

    django.setup()
    from django.conf import settings
    from django.apps import apps
    from django.core import checks
    from django.core.cache import cache
    from django.core.mail import EmailMessage
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    from django.urls import get_resolver

    def django_system_check():
        problems = checks.run_checks()
        serious = [str(problem) for problem in problems if problem.level >= checks.ERROR]
        if serious:
            raise RuntimeError(" | ".join(serious[:10]))
        return f"{len(problems)} warning/info item(s), no errors"

    def database_check():
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            value = cursor.fetchone()[0]
        return f"vendor={connection.vendor}; SELECT 1={value}"

    def migrations_check():
        if connection.vendor == "postgresql" and getattr(settings, "ENABLE_DJANGO_TENANTS", False):
            from django_tenants.utils import get_tenant_model, schema_context

            def app_labels(configured_apps):
                configured = set(configured_apps or ())
                return {
                    config.label for config in apps.get_app_configs()
                    if config.name in configured or any(value.startswith(config.name + ".") for value in configured)
                }

            shared_labels = app_labels(getattr(settings, "SHARED_APPS", ()))
            tenant_labels = app_labels(getattr(settings, "TENANT_APPS", ()))
            public_schema = getattr(settings, "PUBLIC_SCHEMA_NAME", "public")
            with schema_context(public_schema):
                with connection.cursor() as cursor:
                    cursor.execute("SELECT nspname FROM pg_namespace")
                    existing_schemas = {row[0] for row in cursor.fetchall()}
                declared_count = (
                    get_tenant_model().objects.exclude(schema_name="")
                    .exclude(schema_name=public_schema)
                    .count()
                )
                tenant_schemas = list(
                    get_tenant_model().objects.exclude(schema_name="")
                    .exclude(schema_name=public_schema)
                    .filter(schema_name__in=existing_schemas)
                    .values_list("schema_name", flat=True)
                )
            pending = []
            for schema_name, allowed_labels in [(public_schema, shared_labels), *[(name, tenant_labels) for name in tenant_schemas]]:
                with schema_context(schema_name):
                    executor = MigrationExecutor(connection)
                    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
                    pending.extend(
                        f"{schema_name}:{migration.app_label}.{migration.name}"
                        for migration, _ in plan if migration.app_label in allowed_labels
                    )
            if pending:
                raise RuntimeError(f"{len(pending)} pending schema migration(s): {', '.join(pending[:15])}")
            skipped = declared_count - len(tenant_schemas)
            return (
                f"no pending migrations across public + {len(tenant_schemas)} existing tenant schema(s); "
                f"skipped {skipped} declared schema(s) that do not exist"
            )

        executor = MigrationExecutor(connection)
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
        if plan:
            names = [f"{migration.app_label}.{migration.name}" for migration, _ in plan[:15]]
            raise RuntimeError(f"{len(plan)} pending migration(s): {', '.join(names)}")
        return "no pending migrations"

    def cache_check():
        key = f"iranfixit:diagnose:{os.getpid()}"
        cache.set(key, "ok", 30)
        if cache.get(key) != "ok":
            raise RuntimeError("cache round-trip returned a different value")
        cache.delete(key)
        return cache.__class__.__name__

    def urls_check():
        patterns = get_resolver().url_patterns
        return f"{len(patterns)} top-level URL pattern(s) loaded"

    def media_check():
        media_root = Path(settings.MEDIA_ROOT)
        media_root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(prefix="diagnose-", dir=media_root, delete=True) as handle:
            handle.write(b"iranfixit")
            handle.flush()
        return f"writable: {media_root}"

    def disk_check():
        total, used, free = shutil.disk_usage(ROOT)
        free_percent = free / total * 100 if total else 0
        if free_percent < 5:
            raise RuntimeError(f"critically low disk space: {free_percent:.1f}% free")
        return f"free={free / 1024**3:.1f}GiB ({free_percent:.1f}%)"

    checks_result = [
        timed_check("django", django_system_check),
        timed_check("database", database_check),
        timed_check("migrations", migrations_check),
        timed_check("cache", cache_check),
        timed_check("urls", urls_check),
        timed_check("media", media_check),
        timed_check("disk", disk_check),
    ]
    failed = [item for item in checks_result if item["status"] == "failed"]
    report = {
        "product": "IranFixit",
        "version": getattr(settings, "APP_VERSION", "dev"),
        "status": "failed" if failed else "healthy",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "host": socket.gethostname(),
        "runtime": {"python": platform.python_version(), "django": django.get_version(), "os": platform.platform()},
        "checks": checks_result,
    }
    json_report = json.dumps(report, ensure_ascii=False, indent=2)
    text_report = "\n".join([
        f"IranFixit {report['version']} diagnostics — {report['status'].upper()}",
        f"Host: {report['host']}",
        f"Generated: {report['generated_at_utc']}",
        "",
        *[f"[{'OK' if item['status'] == 'ok' else 'FAIL'}] {item['name']} ({item['duration_ms']}ms): {item['detail']}" for item in checks_result],
    ])

    rendered = json_report if args.json else text_report
    try:
        sys.stdout.write(rendered + "\n")
    except UnicodeEncodeError:
        sys.stdout.buffer.write((rendered + "\n").encode("utf-8", "replace"))

    if args.output:
        destination = Path(args.output).expanduser()
        if not destination.is_absolute():
            destination = ROOT / destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json_report if destination.suffix.lower() == ".json" else text_report, encoding="utf-8")

    if args.email:
        recipients = [value.strip() for value in os.getenv("DIAGNOSTIC_REPORT_EMAILS", "").split(",") if value.strip()]
        if not recipients:
            sys.stderr.write("DIAGNOSTIC_REPORT_EMAILS is empty; report was not emailed.\n")
            return 2
        message = EmailMessage(
            subject=f"[IranFixit] diagnostics {report['status']} — {report['host']} — v{report['version']}",
            body=text_report,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=recipients,
        )
        message.attach("iranfixit-diagnostics.json", json_report, "application/json")
        message.send(fail_silently=False)

    return 1 if any(item["critical"] for item in failed) else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        sys.stderr.write(redact(f"diagnose failed before checks completed: {type(exc).__name__}: {exc}\n"))
        if os.getenv("DIAGNOSTIC_DEBUG", "").lower() in {"1", "true", "yes"}:
            traceback.print_exc()
        raise SystemExit(3)
