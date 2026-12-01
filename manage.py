#!/usr/bin/env python
"""Django command entry point.

A bare ``python manage.py runserver`` is intentionally developer-friendly: when
there is no project ``.env`` and no explicit database/environment selection, it
boots the bundled SQLite database in single-schema development mode.  Explicit
environment variables or a real ``.env`` always win, so production keeps its
PostgreSQL/django-tenants requirements.
"""
from pathlib import Path
import os
import sys


BASE_DIR = Path(__file__).resolve().parent
_TRUE = {"1", "true", "yes", "on"}


def _truthy(value: str) -> bool:
    return str(value or "").strip().lower() in _TRUE


def _configure_command_environment() -> bool:
    command = sys.argv[1] if len(sys.argv) > 1 else ""

    if command == "test":
        os.environ.setdefault("DB_ENGINE", "sqlite")
        os.environ.setdefault("ENABLE_DJANGO_TENANTS", "false")
        return False

    force_standalone = _truthy(os.getenv("IRANFIXIT_LOCAL_STANDALONE", ""))
    no_project_env = not (BASE_DIR / ".env").is_file()
    no_explicit_runtime = not os.getenv("DJANGO_ENV") and not os.getenv("DB_ENGINE")
    local_dev_commands = {
        "runserver", "shell", "check", "migrate", "showmigrations",
        "createsuperuser", "bootstrap_superadmin", "reset_superadmin_password",
        "seed_hossein_etesam", "import_legacy_iranfix",
        "financial_integrity_audit", "repair_check_accounting",
        "backfill_repair_analytics", "seed_qa_workshops", "create_panel_test_users",
        "repair_profile_workspace",
        "send_subscription_renewal_reminders", "post_recurring_expenses", "prepare_local", "run_background_worker",
    }
    bare_local_command = command in local_dev_commands and no_project_env and no_explicit_runtime
    local_standalone = force_standalone or bare_local_command

    if local_standalone:
        # Local-only values.  They are deliberately installed before importing
        # settings and only when the user chose standalone mode (or invoked a
        # bare runserver without a .env).  A production .env is never replaced.
        os.environ.setdefault("DJANGO_ENV", "development")
        os.environ.setdefault("DJANGO_DEBUG", "true")
        os.environ.setdefault(
            "DJANGO_SECRET_KEY",
            "iranfixit-local-runserver-only-secret-never-use-this-in-production-274",
        )
        os.environ.setdefault("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost")
        runserver_addr = sys.argv[2] if command == "runserver" and len(sys.argv) > 2 and not sys.argv[2].startswith("-") else "8000"
        if ":" in runserver_addr:
            local_host, local_port = runserver_addr.rsplit(":", 1)
            local_host = local_host or "127.0.0.1"
        else:
            local_host, local_port = "127.0.0.1", runserver_addr
        if not local_port.isdigit():
            local_port = "8000"
        os.environ.setdefault(
            "DJANGO_CSRF_TRUSTED_ORIGINS",
            f"http://127.0.0.1:{local_port},http://localhost:{local_port}",
        )
        os.environ.setdefault("DB_ENGINE", "sqlite")
        os.environ.setdefault("ENABLE_DJANGO_TENANTS", "false")
        os.environ.setdefault("REDIS_URL", "")
        os.environ.setdefault("PUBLIC_DOMAIN", "")
        os.environ.setdefault("PUBLIC_SITE_URL", f"http://127.0.0.1:{local_port}")
        os.environ.setdefault("PANEL_SUBDOMAIN_ENABLED", "false")
        os.environ.setdefault("DJANGO_SECURE_SSL_REDIRECT", "false")
        os.environ.setdefault("DJANGO_SESSION_COOKIE_SECURE", "false")
        os.environ.setdefault("DJANGO_CSRF_COOKIE_SECURE", "false")
        os.environ.setdefault("EMAIL_BACKEND", "django.core.mail.backends.locmem.EmailBackend")
        # Startup must stay fast. Heavy migrations/fixtures are explicit via
        # `python manage.py prepare_local ...`; legacy auto-setup remains opt-in.
        os.environ.setdefault("IRANFIXIT_LOCAL_AUTO_SETUP", "false")
    elif os.name == "nt" and os.getenv("POSTGRES_HOST") == "db":
        # If an explicit Docker-oriented .env is used from Windows/VSCode,
        # connect to the host-published PostgreSQL port instead of Docker DNS.
        os.environ["POSTGRES_HOST"] = "127.0.0.1"

    return local_standalone


def _bootstrap_local_runserver(local_standalone: bool) -> None:
    """Optional compatibility bootstrap for local runserver.

    Since 27.0.90 this is disabled by default because migrations and QA/Legacy
    fixtures made every runserver startup unnecessarily slow, especially on
    Windows. Use `python manage.py prepare_local` explicitly when setup is needed.
    """
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command != "runserver" or not local_standalone:
        return
    if os.getenv("RUN_MAIN", "").lower() == "true":
        return
    if not _truthy(os.getenv("IRANFIXIT_LOCAL_AUTO_SETUP", "false")):
        return

    import django

    django.setup()
    from django.core.management import call_command

    call_command("migrate", interactive=False, verbosity=0)

    # Never mutate privileged accounts during application startup.  Older local
    # builds removed a synthetic QA superuser by username here; if that username
    # had later been intentionally reused, an overwrite/runserver cycle could
    # silently destroy the administrator account.  Superadmin lifecycle is now
    # explicit via bootstrap_superadmin/reset_superadmin_password only.

    if _truthy(os.getenv("IRANFIXIT_LOCAL_SEED_TEST_USERS", "true")):
        try:
            call_command(
                "create_panel_test_users",
                password=os.getenv("IRANFIXIT_LOCAL_TEST_PASSWORD", "IranFixit1405!"),
                # Startup may ensure QA fixtures exist, but it must never rotate
                # passwords of accounts that already exist. Password rotation is
                # explicit via create_panel_test_users --reset-passwords.
                reset_passwords=False,
                # A platform administrator must be created explicitly via the
                # secure bootstrap/createsuperuser path. QA accounts must never
                # become superusers merely because runserver was started.
                include_superadmin=False,
                verbosity=0,
            )
        except Exception as exc:
            # Test accounts must never prevent the application itself from
            # starting.  The command can be rerun manually after inspecting it.
            print(f"[IranFixit local] QA user bootstrap skipped: {exc}", file=sys.stderr)

    if _truthy(os.getenv("IRANFIXIT_LOCAL_SEED_QA_WORKSHOPS", "true")):
        try:
            call_command(
                "seed_qa_workshops",
                count=int(os.getenv("IRANFIXIT_LOCAL_QA_WORKSHOP_COUNT", "5") or "5"),
                password=os.getenv("IRANFIXIT_LOCAL_QA_WORKSHOP_PASSWORD", "123456"),
                reset_passwords=False,
                verbosity=0,
            )
        except Exception as exc:
            print(f"[IranFixit local] QA workshop bootstrap skipped: {exc}", file=sys.stderr)

    if _truthy(os.getenv("IRANFIXIT_LOCAL_SEED_REFERENCE_PEOPLE", "true")):
        try:
            call_command(
                "seed_hossein_etesam",
                password=os.getenv("IRANFIXIT_LOCAL_TEST_PASSWORD", "IranFixit1405!"),
                verbosity=0,
            )
        except Exception as exc:
            print(f"[IranFixit local] reference person bootstrap skipped: {exc}", file=sys.stderr)


def main():
    local_standalone = _configure_command_environment()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    _bootstrap_local_runserver(local_standalone)

    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
