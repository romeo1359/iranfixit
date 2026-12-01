from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.utils import OperationalError
from django.utils import timezone

from repairs.models import InventoryPart, PartOffer, PartRequestChatMessage, PartSeller
from saas.models import Organization, OrganizationMembership
from technicians.models import Technician


class Command(BaseCommand):
    help = "Clean workshop tenant leaks in local part sellers and technicians."

    def add_arguments(self, parser):
        parser.add_argument("--execute", action="store_true", help="Apply deletes/updates. Default is dry-run.")
        parser.add_argument("--since-hours", type=int, default=7, help="Only purge recently created local sellers. Default: 7.")
        parser.add_argument("--all-local-sellers", action="store_true", help="Purge all userless local sellers, not only recent ones.")
        parser.add_argument("--force-linked", action="store_true", help="Also delete local sellers that have offers or chat messages.")

    def handle(self, *args, **options):
        execute = options["execute"]
        cutoff = timezone.now() - timedelta(hours=max(options["since_hours"], 1))
        force_linked = options["force_linked"]

        try:
            report = self._build_report(cutoff, force_linked, options["all_local_sellers"])
        except OperationalError as exc:
            raise CommandError(f"Database is not reachable: {exc}") from exc

        stale_technician_ids = report["stale_technician_ids"]
        normalize_technician_ids = report["normalize_technician_ids"]
        seller_ids = report["seller_ids"]
        linked_seller_ids = report["linked_seller_ids"]
        purge_seller_ids = report["purge_seller_ids"]

        self.stdout.write(f"Mode: {'EXECUTE' if execute else 'DRY-RUN'}")
        self.stdout.write(f"Cutoff: {cutoff.isoformat()}")
        self.stdout.write(f"Stale technicians to delete: {len(stale_technician_ids)}")
        self.stdout.write(f"Invited technicians to normalize from owner to contractor: {len(normalize_technician_ids)}")
        self.stdout.write(f"Local part sellers matched: {len(seller_ids)}")
        self.stdout.write(f"Local part sellers skipped because linked to offers/chat: {len(linked_seller_ids - set(purge_seller_ids))}")
        self.stdout.write(f"Local part sellers to purge: {len(purge_seller_ids)}")

        if not execute:
            self.stdout.write(self.style.WARNING("Dry-run only. Re-run with --execute to apply."))
            return

        with transaction.atomic():
            Technician.all_objects.filter(id__in=normalize_technician_ids).update(employment_type="contractor")
            deleted_technicians, _ = Technician.all_objects.filter(id__in=stale_technician_ids).delete()
            InventoryPart.all_objects.filter(seller_id__in=purge_seller_ids).update(seller=None)
            deleted_sellers, _ = PartSeller.objects.filter(id__in=purge_seller_ids).delete()

        self.stdout.write(self.style.SUCCESS(f"Deleted technicians: {deleted_technicians}"))
        self.stdout.write(self.style.SUCCESS(f"Deleted local part sellers: {deleted_sellers}"))

    def _build_report(self, cutoff, force_linked, all_local_sellers):
        stale_technician_ids = set()
        normalize_technician_ids = set()
        for org in Organization.objects.filter(organization_type=Organization.TYPE_WORKSHOP, owner_id__isnull=False):
            other_owner_ids = set(
                Organization.objects.filter(
                    organization_type=Organization.TYPE_WORKSHOP,
                    owner_id__isnull=False,
                )
                .exclude(pk=org.pk)
                .values_list("owner_id", flat=True)
            )
            invited_user_ids = set(
                OrganizationMembership.objects.filter(
                    organization_id=org.pk,
                    role="technician",
                    status="active",
                ).values_list("user_id", flat=True)
            )
            stale_technician_ids.update(
                Technician.all_objects.filter(
                    organization_id=org.pk,
                    user_id__in=other_owner_ids,
                )
                .exclude(user_id__in=invited_user_ids)
                .values_list("id", flat=True)
            )
            stale_technician_ids.update(
                Technician.all_objects.filter(
                    organization_id=org.pk,
                    employment_type="owner",
                )
                .exclude(user_id=org.owner_id)
                .exclude(user_id__in=invited_user_ids)
                .values_list("id", flat=True)
            )
            normalize_technician_ids.update(
                Technician.all_objects.filter(
                    organization_id=org.pk,
                    user_id__in=invited_user_ids,
                    employment_type="owner",
                )
                .exclude(user_id=org.owner_id)
                .values_list("id", flat=True)
            )

        local_sellers = PartSeller.objects.filter(user__isnull=True)
        if not all_local_sellers:
            local_sellers = local_sellers.filter(created_at__gte=cutoff)
        seller_ids = list(local_sellers.values_list("id", flat=True))
        linked_seller_ids = set(PartOffer.all_objects.filter(seller_id__in=seller_ids).values_list("seller_id", flat=True))
        linked_seller_ids.update(
            PartRequestChatMessage.all_objects.filter(seller_id__in=seller_ids).values_list("seller_id", flat=True)
        )
        purge_seller_ids = [sid for sid in seller_ids if force_linked or sid not in linked_seller_ids]

        return {
            "stale_technician_ids": stale_technician_ids,
            "normalize_technician_ids": normalize_technician_ids,
            "seller_ids": seller_ids,
            "linked_seller_ids": linked_seller_ids,
            "purge_seller_ids": purge_seller_ids,
        }
