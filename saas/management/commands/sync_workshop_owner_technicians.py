from django.core.management.base import BaseCommand

from saas.models import Organization
from saas.services import (
    public_schema_context,
    reconcile_workshop_owner_technician,
)


class Command(BaseCommand):
    help = "Ensure every workshop owner also has an active owner-technician profile."

    def handle(self, *args, **options):
        with public_schema_context():
            organization_ids = list(
                Organization.objects.filter(
                    organization_type=Organization.TYPE_WORKSHOP,
                    owner_id__isnull=False,
                ).values_list("id", flat=True)
            )
        created = updated = failed = 0
        for organization_id in organization_ids:
            try:
                result = reconcile_workshop_owner_technician(organization_id)
                if not result.get("ok"):
                    failed += 1
                    self.stderr.write(
                        f"organization={organization_id}: {result.get('status')}"
                    )
                    continue
                created += result["created"]
                updated += result["updated"]
            except Exception as exc:
                failed += 1
                self.stderr.write(f"organization={organization_id}: {exc}")
        self.stdout.write(
            self.style.SUCCESS(
                f"owner technicians synced. created={created} updated={updated} failed={failed}"
            )
        )
        if failed:
            raise SystemExit(1)
