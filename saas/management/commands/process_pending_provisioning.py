from django.core.management.base import BaseCommand
from saas.services import process_pending_profile_provisioning

class Command(BaseCommand):
    help = "ساخت فضای کاری حساب‌های فعال در صف، خارج از درخواست وب"
    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=20)
    def handle(self, *args, **options):
        rows = process_pending_profile_provisioning(max(1, options["limit"]))
        ok = sum(1 for _pk, success, _err in rows if success)
        failed = len(rows) - ok
        self.stdout.write(self.style.SUCCESS(f"processed={len(rows)} ready={ok} failed={failed}"))
        for pk, success, error in rows:
            if not success:
                self.stderr.write(f"profile={pk}: {error}")
