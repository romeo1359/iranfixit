from __future__ import annotations

import gc
import time

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import close_old_connections


class Command(BaseCommand):
    help = (
        "Run IranFixit background jobs in one long-lived Django process. "
        "This avoids importing/booting Django every 30 seconds on small VPS hosts."
    )

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=int, default=30, help="Seconds between SMS/provisioning passes (minimum 10).")
        parser.add_argument("--sms-limit", type=int, default=100, help="Maximum SMS rows processed per pass.")
        parser.add_argument("--once", action="store_true", help="Run one complete pass and exit (useful for diagnostics).")

    def _safe_call(self, command: str, **kwargs):
        try:
            close_old_connections()
            call_command(command, verbosity=0, **kwargs)
        except Exception as exc:  # A single optional job must not kill the worker.
            self.stderr.write(self.style.WARNING(f"[background-worker] {command} failed: {exc}"))
        finally:
            close_old_connections()

    def handle(self, *args, **options):
        interval = max(10, int(options["interval"] or 30))
        sms_limit = max(1, int(options["sms_limit"] or 100))
        once = bool(options["once"])

        self.stdout.write(self.style.SUCCESS(
            f"IranFixit background worker started (interval={interval}s, sms_limit={sms_limit})."
        ))

        now = time.monotonic()
        next_reconcile = now + 60
        next_hourly = now + 3600
        loop_count = 0

        try:
            while True:
                loop_started = time.monotonic()

                self._safe_call("process_sms_queue", limit=sms_limit)
                self._safe_call("process_pending_provisioning", limit=10)

                now = time.monotonic()
                if once or now >= next_reconcile:
                    self._safe_call("reconcile_sms_delivery", limit=100)
                    next_reconcile = now + 60

                if once or now >= next_hourly:
                    self._safe_call("schedule_smart_debt_reminders", limit=300)
                    self._safe_call("send_weekly_financial_backups", limit=1000)
                    self._safe_call("send_theft_renewal_reminders", limit=100)
                    self._safe_call("send_subscription_renewal_reminders", limit=200)
                    self._safe_call("reconcile_subscription_entitlements", limit=1000)
                    self._safe_call("post_recurring_expenses", all_tenants=True)
                    self._safe_call("close_stale_tickets")
                    next_hourly = now + 3600

                loop_count += 1
                if loop_count % 20 == 0:
                    gc.collect()

                if once:
                    break

                elapsed = time.monotonic() - loop_started
                time.sleep(max(1.0, interval - elapsed))
        except KeyboardInterrupt:
            self.stdout.write(self.style.WARNING("IranFixit background worker stopped."))
        finally:
            close_old_connections()
