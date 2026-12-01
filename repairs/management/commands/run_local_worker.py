from __future__ import annotations

import time

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import close_old_connections


class Command(BaseCommand):
    help = "Run the safe standalone SMS worker for local development."

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=int, default=30, help="Seconds between queue checks.")
        parser.add_argument("--limit", type=int, default=50, help="Maximum messages checked per pass.")
        parser.add_argument("--once", action="store_true", help="Run one pass and exit.")
        parser.add_argument(
            "--send",
            action="store_true",
            help="Allow real SMS delivery. The safe default is dry-run.",
        )

    def handle(self, *args, **options):
        interval = max(5, int(options["interval"]))
        limit = max(1, int(options["limit"]))
        dry_run = not bool(options["send"])
        self.stdout.write(
            self.style.SUCCESS(
                f"Local worker started (interval={interval}s, SMS dry-run={dry_run})."
            )
        )
        renewal_tick = 0
        finance_tick = 0
        try:
            while True:
                close_old_connections()
                call_command("process_sms_queue", limit=limit, dry_run=dry_run)
                # Failed/pending business registrations must not stay without a
                # workspace during local acceptance testing. This is a cheap,
                # bounded idempotent pass and does not seed or migrate data.
                call_command("process_pending_provisioning", limit=5)
                renewal_tick += 1
                finance_tick += 1
                if renewal_tick >= 120 or options["once"]:
                    call_command("send_subscription_renewal_reminders", limit=200, dry_run=dry_run)
                    renewal_tick = 0
                if finance_tick >= 120 or options["once"]:
                    call_command("post_recurring_expenses", all_tenants=True)
                    finance_tick = 0
                close_old_connections()
                if options["once"]:
                    break
                time.sleep(interval)
        except KeyboardInterrupt:
            self.stdout.write(self.style.WARNING("Local worker stopped."))
        finally:
            close_old_connections()
