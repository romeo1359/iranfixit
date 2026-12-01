from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from saas.models import AccountProfile, Organization, OrganizationMembership
from saas.services import _ensure_tenant_side_profile, approve_profile


ROLE_TO_ORGANIZATION_TYPE = {
    "workshop_owner": Organization.TYPE_WORKSHOP,
    "supplier": Organization.TYPE_SUPPLIER,
    "warranty_company": Organization.TYPE_WARRANTY,
    "courier": Organization.TYPE_COURIER,
}


class Command(BaseCommand):
    help = "Safely attach an active professional profile to an existing unowned workspace."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        target = parser.add_mutually_exclusive_group(required=True)
        target.add_argument("--organization-id", type=int)
        target.add_argument(
            "--create",
            action="store_true",
            help="Create a new isolated workspace instead of claiming an existing organization.",
        )
        parser.add_argument("--commit", action="store_true", help="Apply changes; default is dry-run.")

    def handle(self, *args, **options):
        username = options["username"].strip()
        user = get_user_model().objects.filter(username=username).first()
        if not user:
            raise CommandError(f"User {username!r} does not exist.")
        profile = AccountProfile.objects.filter(user=user).first()
        if not profile or profile.status != "active":
            raise CommandError("The account needs an active AccountProfile before workspace repair.")
        expected_type = ROLE_TO_ORGANIZATION_TYPE.get(profile.public_role)
        if not expected_type:
            raise CommandError(f"Profile role {profile.public_role!r} does not own a business workspace.")
        if options["create"]:
            existing = Organization.objects.filter(
                owner=user,
                organization_type=expected_type,
                status__in=["pending", "trial", "active"],
            ).first()
            self.stdout.write(
                f"user={user.username} profile_role={profile.public_role} "
                f"action={'reuse' if existing else 'create'} workspace"
            )
            if not options["commit"]:
                self.stdout.write(self.style.WARNING("DRY-RUN only; no workspace was created."))
                return
            organization = approve_profile(profile, approved_by=profile.approved_by)
            self.stdout.write(
                self.style.SUCCESS(
                    f"Workspace #{organization.pk} ({organization.name}) and tenant profile are ready."
                )
            )
            return

        organization = Organization.objects.filter(pk=options["organization_id"]).first()
        if not organization:
            raise CommandError("Target organization does not exist.")
        if organization.organization_type != expected_type:
            raise CommandError("Target organization type does not match the profile role.")
        if organization.owner_id not in {None, user.pk}:
            raise CommandError("Target organization is already owned by another account.")
        conflicting = Organization.objects.filter(
            owner=user,
            organization_type=expected_type,
            status__in=["pending", "trial", "active"],
        ).exclude(pk=organization.pk).first()
        if conflicting:
            raise CommandError(f"User already owns workspace #{conflicting.pk} ({conflicting.name}).")

        self.stdout.write(
            f"user={user.username} profile_role={profile.public_role} "
            f"organization={organization.pk}:{organization.name} schema={organization.schema_name}"
        )
        if not options["commit"]:
            self.stdout.write(self.style.WARNING("DRY-RUN only; no workspace ownership was changed."))
            return

        with transaction.atomic():
            organization = Organization.objects.select_for_update().get(pk=organization.pk)
            if organization.owner_id not in {None, user.pk}:
                raise CommandError("Target organization ownership changed during the repair.")
            organization.owner = user
            if organization.status == "pending":
                organization.status = "trial" if expected_type == Organization.TYPE_WORKSHOP else "active"
            organization.save(update_fields=["owner", "status", "updated_at"])
            OrganizationMembership.objects.update_or_create(
                organization=organization,
                user=user,
                defaults={
                    "role": "owner",
                    "status": "active",
                    "is_primary": True,
                    "is_internal_account": False,
                },
            )
            metadata = dict(profile.metadata or {})
            metadata.update(
                {
                    "provisioning_state": "ready",
                    "provisioning_error": "",
                    "organization_id": organization.pk,
                    "provisioning_finished_at": timezone.now().isoformat(),
                    "workspace_repaired_manually": True,
                }
            )
            AccountProfile.objects.filter(pk=profile.pk).update(metadata=metadata)
        _ensure_tenant_side_profile(profile, organization, expected_type)
        self.stdout.write(self.style.SUCCESS("Workspace ownership, membership and tenant profile were repaired."))
