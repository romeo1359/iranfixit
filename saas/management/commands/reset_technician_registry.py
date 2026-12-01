from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django_tenants.utils import get_tenant_model, schema_context

from repairs.models import RepairIssueCost
from saas.models import AccountProfile, OrganizationMembership
from technicians.models import Technician

CONFIRM = "RESET-TECHNICIANS-20.21.1"


class Command(BaseCommand):
    help = (
        "Reset technician memberships and tenant technician records after a database backup. "
        "Technician-only auth users are privacy-cleared and tombstoned instead of ORM-deleted, "
        "because shared users have reverse relations to tenant-only tables."
    )

    def add_arguments(self, parser):
        parser.add_argument("--confirm", required=True)
        parser.add_argument(
            "--keep-user-accounts",
            action="store_true",
            help="Keep technician-only login identities instead of tombstoning them.",
        )

    @staticmethod
    def _tombstone_username(user_id: int) -> str:
        return f"reset.tech.{user_id}.{timezone.now():%Y%m%d%H%M%S}"

    def handle(self, *args, **options):
        if options["confirm"] != CONFIRM:
            raise CommandError(f"Use --confirm {CONFIRM}")

        User = get_user_model()
        Tenant = get_tenant_model()

        with schema_context("public"):
            technician_user_ids = set(
                OrganizationMembership.objects.filter(role="technician").values_list("user_id", flat=True)
            )
            technician_user_ids.update(
                AccountProfile.objects.filter(public_role="technician").values_list("user_id", flat=True)
            )
            protected = set(Tenant.objects.exclude(owner_id=None).values_list("owner_id", flat=True))
            protected.update(
                OrganizationMembership.objects.exclude(role="technician").values_list("user_id", flat=True)
            )
            protected.update(User.objects.filter(is_staff=True).values_list("id", flat=True))
            memberships = OrganizationMembership.objects.filter(role="technician").count()
            tenant_schemas = list(
                Tenant.objects.exclude(schema_name="public").values_list("schema_name", flat=True)
            )

        tenant_rows = detached = 0
        failures: list[str] = []
        for schema_name in tenant_schemas:
            try:
                with schema_context(schema_name), transaction.atomic():
                    detached += RepairIssueCost.all_objects.filter(
                        technician__isnull=False
                    ).update(technician=None)
                    count = Technician.all_objects.count()
                    Technician.all_objects.all().delete()
                    tenant_rows += count
            except Exception as exc:  # keep public reset atomic if any tenant fails
                failures.append(f"{schema_name}: {exc}")
                self.stderr.write(self.style.ERROR(f"{schema_name}: {exc}"))

        if failures:
            raise CommandError(
                "Tenant reset failed; public memberships were not removed. "
                "Re-run after fixing: " + " | ".join(failures)
            )

        tombstoned_users = 0
        with schema_context("public"), transaction.atomic():
            OrganizationMembership.objects.filter(role="technician").delete()

            deletable = technician_user_ids - protected
            for profile in AccountProfile.objects.filter(user_id__in=technician_user_ids).iterator():
                meta = dict(profile.metadata or {})
                meta.pop("workshop_invitations", None)

                if profile.user_id in deletable and not options["keep_user_accounts"]:
                    # Privacy-clear the technician identity while keeping the shared User PK alive.
                    # Physical User.delete() is unsafe here because Django's deletion collector
                    # follows reverse relations into tenant-only M2M tables that do not exist in public.
                    profile.public_role = "individual"
                    profile.status = "rejected"
                    profile.phone = f"reset-{profile.user_id}"
                    profile.national_code = ""
                    profile.gender = ""
                    profile.province = ""
                    profile.city = ""
                    profile.address = ""
                    profile.postal_code = ""
                    profile.latitude = None
                    profile.longitude = None
                    profile.organization_name = ""
                    profile.license_number = ""
                    profile.license_image = None
                    profile.expertise = ""
                    profile.vehicle_plate = ""
                    profile.approved_by = None
                    profile.approved_at = None
                    profile.verification_note = (
                        "هویت تعمیرکار در بازنشانی امن 20.21.1 پاک شد؛ ثبت‌نام مجدد مجاز است."
                    )
                    profile.metadata = {
                        "technician_registry_reset": "20.21.1",
                        "reset_at": timezone.now().isoformat(),
                    }
                    profile.save()
                else:
                    if profile.public_role == "technician":
                        profile.status = "pending"
                        profile.verification_note = (
                            "پرونده تعمیرکار در بازنشانی 20.21.1 پاک شد؛ اتصال مجدد به تعمیرگاه لازم است."
                        )
                    profile.metadata = meta
                    fields = ["metadata", "updated_at"]
                    if profile.public_role == "technician":
                        fields += ["status", "verification_note"]
                    profile.save(update_fields=fields)

            if not options["keep_user_accounts"]:
                for user in User.objects.filter(
                    id__in=deletable,
                    is_superuser=False,
                ).iterator():
                    user.username = self._tombstone_username(user.pk)
                    user.first_name = ""
                    user.last_name = ""
                    user.email = ""
                    user.is_active = False
                    user.set_unusable_password()
                    user.save(
                        update_fields=[
                            "username",
                            "first_name",
                            "last_name",
                            "email",
                            "is_active",
                            "password",
                        ]
                    )
                    tombstoned_users += 1

        self.stdout.write(
            self.style.SUCCESS(
                "reset complete: "
                f"memberships={memberships}, tenant_profiles={tenant_rows}, "
                f"detached_assignments={detached}, tombstoned_users={tombstoned_users}"
            )
        )
