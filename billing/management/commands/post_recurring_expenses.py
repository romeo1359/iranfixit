from django.core.management.base import BaseCommand

from billing.management.commands._financial_base import add_tenant_arguments, organization_schema, selected_organizations
from billing.views import ensure_monthly_expenses


class Command(BaseCommand):
    help = "Post due recurring monthly expenses outside HTTP request handling."

    def add_arguments(self, parser):
        add_tenant_arguments(parser)

    def handle(self, *args, **options):
        total = 0
        for organization in selected_organizations(tenant=options.get("tenant"), all_tenants=options.get("all_tenants")):
            with organization_schema(organization):
                before = None
                # The posting function itself is idempotent by category+period.
                ensure_monthly_expenses()
                total += 1
        self.stdout.write(self.style.SUCCESS(f"Recurring expense posting checked for {total} tenant(s)."))
