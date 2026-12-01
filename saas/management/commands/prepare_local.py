from __future__ import annotations

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        "Prepare the standalone local database explicitly. Heavy fixtures are opt-in so "
        "ordinary runserver startup stays fast."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--qa-workshops",
            action="store_true",
            help="Ensure the five isolated QA workshops used for workflow testing.",
        )
        parser.add_argument(
            "--panel-test-users",
            action="store_true",
            help="Ensure generic panel-role QA users.",
        )
        parser.add_argument(
            "--reference-workshop",
            action="store_true",
            help="Link/import the bundled SonyTel reference workshop snapshot.",
        )
        parser.add_argument(
            "--analytics",
            action="store_true",
            help="Backfill repair analytics after migrations/fixtures.",
        )
        parser.add_argument(
            "--reset-qa-passwords",
            action="store_true",
            help="Explicitly reset only QA account passwords; never real/superuser accounts.",
        )
        parser.add_argument("--password", default="123456", help="QA password when QA fixtures are requested.")

    def handle(self, *args, **options):
        if getattr(settings, "IS_PRODUCTION", False):
            raise CommandError("prepare_local is only available in local/development mode.")
        if getattr(settings, "DB_ENGINE", "") != "sqlite":
            raise CommandError("prepare_local expects the standalone SQLite profile.")

        self.stdout.write("Applying local migrations...")
        call_command("migrate", interactive=False, verbosity=1)

        password = str(options["password"] or "123456")
        reset_passwords = bool(options["reset_qa_passwords"])

        if options["panel_test_users"]:
            self.stdout.write("Ensuring generic panel QA users...")
            call_command(
                "create_panel_test_users",
                password=password,
                reset_passwords=reset_passwords,
                include_superadmin=False,
                verbosity=1,
            )

        if options["qa_workshops"]:
            self.stdout.write("Ensuring five QA workshops...")
            call_command(
                "seed_qa_workshops",
                count=5,
                password=password,
                reset_passwords=reset_passwords,
                verbosity=1,
            )

        if options["reference_workshop"]:
            self.stdout.write("Preparing bundled reference workshop snapshot...")
            call_command("seed_hossein_etesam", verbosity=1)

        if options["analytics"]:
            self.stdout.write("Backfilling repair analytics...")
            call_command("backfill_repair_analytics", verbosity=1)

        self.stdout.write(self.style.SUCCESS("Local preparation completed. Ordinary runserver can now start without fixture work."))
