from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from customers.models import Customer
from repairs.models import Repair
from saas.models import WorkshopOutsourceJob
from saas.services import (
    operational_schema_for_organization,
    public_schema_context,
    tenant_schema_context,
)


class Command(BaseCommand):
    help = "Mark destination-side outsource customers as their source workshop colleague."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist changes; without this flag the command only reports what would change.",
        )

    def handle(self, *args, **options):
        apply_changes = options["apply"]
        with public_schema_context():
            jobs = list(
                WorkshopOutsourceJob.objects.select_related("source_organization", "target_organization")
                .filter(target_repair_id__isnull=False)
                .exclude(status="cancelled")
                .order_by("id")
            )

        changed = 0
        skipped = 0
        failures = []
        for job in jobs:
            schema_name = job.target_schema_name or operational_schema_for_organization(job.target_organization)
            if not schema_name:
                failures.append(f"job={job.pk}: destination schema is unavailable")
                continue
            try:
                with tenant_schema_context(schema_name), transaction.atomic():
                    repair = (
                        Repair.all_objects.select_related("device__customer")
                        .filter(pk=job.target_repair_id, organization_id=job.target_organization_id)
                        .first()
                    )
                    if not repair or not repair.device_id or not repair.device.customer_id:
                        skipped += 1
                        continue

                    customer = repair.device.customer
                    updates = []
                    desired = {
                        "name": (job.source_organization.name or "تعمیرگاه همکار")[:200],
                        "is_colleague": True,
                        "shop_name": "",
                        "source": "colleague",
                    }
                    for field, value in desired.items():
                        if getattr(customer, field) != value:
                            setattr(customer, field, value)
                            updates.append(field)
                    if not updates:
                        skipped += 1
                        continue
                    if apply_changes:
                        customer.save(update_fields=[*updates, "updated_at"])
                    changed += 1
            except Exception as exc:  # Keep failures explicit while processing other tenants.
                failures.append(f"job={job.pk}: {exc.__class__.__name__}: {exc}")

        mode = "Updated" if apply_changes else "Would update"
        self.stdout.write(f"{mode}: {changed}; unchanged/missing: {skipped}; failed: {len(failures)}")
        for failure in failures:
            self.stderr.write(failure)
        if failures:
            raise CommandError("Some outsource destination customers could not be normalized.")
