from django.core.management.base import BaseCommand, CommandError

from saas.models import OrganizationMembership
from saas.services import public_schema_context, reconcile_technician_membership_record


class Command(BaseCommand):
    help = (
        "Restore tenant Technician rows for active public technician memberships "
        "without changing historical repair records."
    )

    def add_arguments(self, parser):
        parser.add_argument("--organization-id", type=int, default=None)
        parser.add_argument("--membership-id", type=int, default=None)
        parser.add_argument("--limit", type=int, default=5000)

    def handle(self, *args, **options):
        with public_schema_context():
            queryset = OrganizationMembership.objects.filter(
                role="technician",
                status="active",
                created_by_id__isnull=False,
                is_primary=False,
                organization__status__in=["trial", "active"],
            ).order_by("organization_id", "id")
            if options["organization_id"]:
                queryset = queryset.filter(organization_id=options["organization_id"])
            if options["membership_id"]:
                queryset = queryset.filter(id=options["membership_id"])
            membership_ids = list(
                queryset.values_list("id", flat=True)[: max(options["limit"], 1)]
            )

        counters = {"existing": 0, "created": 0, "relinked": 0, "failed": 0}
        for membership_id in membership_ids:
            try:
                result = reconcile_technician_membership_record(
                    membership_id,
                    force_active=True,
                )
            except Exception as exc:  # command must continue across tenants
                counters["failed"] += 1
                self.stderr.write(
                    self.style.ERROR(f"membership={membership_id}: {exc}")
                )
                continue
            status = result.get("status", "failed")
            counters[status if status in counters else "failed"] += 1
            self.stdout.write(
                f"membership={membership_id} status={status} "
                f"schema={result.get('schema_name', '-')} "
                f"technician={result.get('technician_id', '-')}"
            )

        summary = "Technician membership reconciliation completed: " + ", ".join(
            f"{key}={value}" for key, value in counters.items()
        )
        if counters["failed"]:
            raise CommandError(summary)
        self.stdout.write(self.style.SUCCESS(summary))
