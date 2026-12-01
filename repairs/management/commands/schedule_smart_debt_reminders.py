from django.core.cache import cache
from django.core.management.base import BaseCommand

from repairs.debt_reminders import schedule_smart_debt_reminders
from saas.models import Organization
from saas.context import reset_current_organization_id, set_current_organization_id
from saas.services import operational_schema_for_organization


class Command(BaseCommand):
    help = "Schedule tenant-aware, behavior-based debt reminder SMS messages."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=300)
        parser.add_argument("--force", action="store_true")

    def handle(self, *args, **options):
        total_checked = total_created = 0
        tenants = Organization.objects.filter(status__in=["trial", "active", "suspended"]).exclude(schema_name="")
        for tenant in tenants.iterator():
            key = f"ifx:smart-debt-reminder:{tenant.id}"
            if not options["force"] and not cache.add(key, "1", timeout=3600):
                continue
            token = set_current_organization_id(tenant.id)
            try:
                operational_schema = operational_schema_for_organization(tenant)
                try:
                    from django_tenants.utils import schema_context
                    with schema_context(operational_schema):
                        checked, created = schedule_smart_debt_reminders(limit=options["limit"])
                except ImportError:
                    checked, created = schedule_smart_debt_reminders(limit=options["limit"])
            finally:
                reset_current_organization_id(token)
            total_checked += checked
            total_created += created
            self.stdout.write(f"{tenant.schema_name} -> {operational_schema}: checked={checked}, queued={created}")
        self.stdout.write(self.style.SUCCESS(f"checked={total_checked}, queued={total_created}"))
