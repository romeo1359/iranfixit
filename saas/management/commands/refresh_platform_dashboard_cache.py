from time import perf_counter

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Refresh expensive cross-tenant dashboard aggregates outside user requests."

    def handle(self, *args, **options):
        from saas.views import _platform_operational_report, _platform_part_market_report
        from saas.ssl_status import platform_ssl_status

        started = perf_counter()
        part_report = _platform_part_market_report(force_refresh=True)
        operational_report = _platform_operational_report(force_refresh=True)
        platform_ssl_status(force_refresh=True)
        elapsed = perf_counter() - started
        self.stdout.write(self.style.SUCCESS(
            "Platform dashboard cache refreshed: "
            f"repairs={operational_report.get('receptions_total', 0)}, "
            f"part_requests={part_report.get('request_count', 0)}, "
            f"elapsed={elapsed:.2f}s"
        ))
