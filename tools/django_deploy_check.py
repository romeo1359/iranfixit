#!/usr/bin/env python3
"""Bounded production readiness check for deployment scripts.

The check runs inside the application container, prints useful diagnostics on a
hang, closes database connections and exits with os._exit so non-daemon threads
cannot keep an otherwise successful deployment verification alive forever.
"""
from __future__ import annotations

import argparse
import faulthandler
import os
import signal
import sys
import threading
from pathlib import Path


def _flush_and_exit(code: int) -> None:
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        os._exit(code)


def _bootstrap_project_root() -> Path:
    """Make direct execution from /app/tools behave exactly like manage.py.

    Python sets sys.path[0] to the script directory when a file is executed as
    ``python tools/django_deploy_check.py``.  Without this bootstrap, the
    sibling ``config`` package is invisible even though the running ASGI
    application is healthy.
    """
    root = Path(__file__).resolve().parents[1]
    root_text = str(root)
    if root_text not in sys.path:
        sys.path.insert(0, root_text)
    os.chdir(root)
    return root


def main() -> None:
    _bootstrap_project_root()
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=int, default=75)
    args = parser.parse_args()
    timeout = max(15, min(args.timeout, 300))

    faulthandler.enable(all_threads=True)
    heartbeat_stop = threading.Event()

    def heartbeat():
        elapsed = 0
        while not heartbeat_stop.wait(10):
            elapsed += 10
            print(
                f"Django readiness is still running: {elapsed}/{timeout} seconds...",
                flush=True,
            )

    threading.Thread(target=heartbeat, name="django-readiness-heartbeat", daemon=True).start()
    print("Django readiness: initializing application and checks...", flush=True)

    def on_timeout(_signum, _frame):
        print(
            f"ERROR: Django readiness check exceeded {timeout} seconds. "
            "Python stack traces follow:",
            file=sys.stderr,
            flush=True,
        )
        faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
        _flush_and_exit(124)

    signal.signal(signal.SIGALRM, on_timeout)
    signal.alarm(timeout)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

    try:
        import django

        django.setup()
        from django.core.management import call_command
        from django.db import connections

        # --deploy includes the normal checks as well as production checks, so
        # running a second parallel manage.py check only adds time and another
        # possible hang point.
        call_command("check", deploy=True, fail_level="ERROR", verbosity=1)
        connections.close_all()
        signal.alarm(0)
        heartbeat_stop.set()
        print("Django production readiness check passed.", flush=True)
        _flush_and_exit(0)
    except SystemExit:
        raise
    except BaseException as exc:
        signal.alarm(0)
        heartbeat_stop.set()
        print(f"ERROR: Django readiness check failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
        _flush_and_exit(1)


if __name__ == "__main__":
    main()
