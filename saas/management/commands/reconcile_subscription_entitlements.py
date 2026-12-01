from django.core.management.base import BaseCommand

from saas.models import Organization
from saas.services import public_schema_context, reconcile_subscription_entitlements


class Command(BaseCommand):
    help = "Expire ended panels, fall back to free 18 months, and disable purchased add-ons without an active annual panel."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=1000)
        parser.add_argument("--organization-id", type=int)

    def handle(self, *args, **options):
        limit = max(1, int(options.get("limit") or 1000))
        organization_id = options.get("organization_id")
        transitioned = 0
        disabled_modules = 0
        checked = 0
        with public_schema_context():
            qs = Organization.objects.exclude(status="closed").order_by("id")
            if organization_id:
                qs = qs.filter(pk=organization_id)
            for organization in qs[:limit]:
                before = organization.subscriptions.order_by("-ends_at", "-id").first()
                before_id = getattr(before, "id", None)
                result = reconcile_subscription_entitlements(organization)
                checked += 1
                disabled_modules += int(result.get("disabled_modules") or 0)
                after = result.get("subscription")
                if after and after.id != before_id and getattr(after.plan, "code", "") == "free":
                    transitioned += 1
        self.stdout.write(self.style.SUCCESS(
            f"subscription reconciliation: checked={checked}, free_fallbacks={transitioned}, disabled_modules={disabled_modules}"
        ))
