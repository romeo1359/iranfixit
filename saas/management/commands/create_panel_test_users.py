from __future__ import annotations

import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from saas.models import AccountProfile, Organization, OrganizationMembership
from saas.services import (
    approve_profile_on_public_schema,
    public_schema_context,
    reconcile_technician_membership_record,
    sync_membership_group,
    operational_schema_for_organization,
    tenant_schema_context,
)


PREFIX = "qa_iranfixit_"
PUBLIC_ROLES = (
    "individual",
    "workshop_owner",
    "technician",
    "supplier",
    "warranty_company",
    "courier",
)
INTERNAL_ROLES = ("secretary", "technician", "accountant", "reception")


class Command(BaseCommand):
    help = (
        "Create isolated QA users for every public/internal panel. It never deletes or "
        "changes real users/superusers; --reset only removes qa_iranfixit_* accounts."
    )

    def add_arguments(self, parser):
        parser.add_argument("--organization-id", type=int, default=None, help="Workshop used for internal-role memberships.")
        parser.add_argument("--password", default="", help="Optional shared QA password; otherwise one random password is generated.")
        parser.add_argument("--reset", action="store_true", help="Delete only users whose username starts with qa_iranfixit_.")
        parser.add_argument("--include-superadmin", action="store_true", help="Create qa_iranfixit_superadmin; never touches existing superusers.")
        parser.add_argument(
            "--reset-passwords",
            action="store_true",
            help="Explicitly reset passwords of existing qa_iranfixit_* users to --password. Existing QA passwords are preserved by default.",
        )
        parser.add_argument("--allow-production", action="store_true", help="Required if settings.IS_PRODUCTION is true.")

    def handle(self, *args, **options):
        if getattr(settings, "IS_PRODUCTION", False) and not options["allow_production"]:
            raise CommandError("Refusing to create QA users in production without --allow-production.")

        User = get_user_model()
        password = options["password"] or f"IFqa!{secrets.token_urlsafe(10)}"
        rows = []

        with public_schema_context(), transaction.atomic():
            if options["reset"]:
                qs = User.objects.filter(username__startswith=PREFIX)
                deleted = qs.count()
                qs.delete()
                self.stdout.write(self.style.WARNING(f"Removed {deleted} QA users only."))
            workshop = None
            if options["organization_id"]:
                workshop = Organization.objects.filter(
                    pk=options["organization_id"],
                    organization_type=Organization.TYPE_WORKSHOP,
                ).first()
                if not workshop:
                    raise CommandError("--organization-id must point to a workshop organization.")

            for index, role in enumerate(PUBLIC_ROLES, start=1):
                username = f"{PREFIX}{role}"
                user, created_user = User.objects.get_or_create(username=username)
                user.first_name = "QA"
                user.last_name = role
                user.email = f"{username}@example.invalid"
                user.is_active = True
                if created_user or options["reset_passwords"]:
                    user.set_password(password)
                user.save()
                profile, _ = AccountProfile.objects.update_or_create(
                    user=user,
                    defaults={
                        "public_role": role,
                        "status": "active",
                        "phone": f"09000001{index:03d}",
                        "organization_name": f"QA {role}",
                        "province": "تهران",
                        "city": "تهران",
                        "address": "تهران، نشانی آزمایشی ایران فیکسیت",
                        "latitude": "35.6892000",
                        "longitude": "51.3890000",
                        "metadata": {"qa_account": True},
                    },
                )
                if role in {"workshop_owner", "supplier", "warranty_company", "courier"}:
                    organization = approve_profile_on_public_schema(profile, approved_by=None)
                    if role == "workshop_owner" and workshop is None:
                        workshop = organization
                rows.append((username, role, getattr(organization, "id", "-") if role in {"workshop_owner", "supplier", "warranty_company", "courier"} else "-"))

            if workshop is None:
                raise CommandError("Could not resolve/create a workshop for internal QA users.")

            owner_user = workshop.owner

            # Keep one public technician account fully connected to the QA workshop.
            # This is the user intended for end-to-end technician portal testing.
            sample_technician_user = User.objects.get(username=f"{PREFIX}technician")
            technician_membership, _ = OrganizationMembership.objects.update_or_create(
                organization=workshop,
                user=sample_technician_user,
                defaults={
                    "role": "technician",
                    "status": "active",
                    "is_primary": False,
                    "is_internal_account": False,
                    "created_by": owner_user,
                },
            )
            sync_membership_group(technician_membership)
            reconcile_technician_membership_record(technician_membership.pk, force_active=True)
            rows.append((f"{PREFIX}technician", "technician:test-assigned", workshop.pk))

            for index, role in enumerate(INTERNAL_ROLES, start=20):
                username = f"{PREFIX}staff_{role}"
                user, created_user = User.objects.get_or_create(username=username)
                user.first_name = "QA"
                user.last_name = role
                user.email = f"{username}@example.invalid"
                user.is_active = True
                if created_user or options["reset_passwords"]:
                    user.set_password(password)
                user.save()
                AccountProfile.objects.update_or_create(
                    user=user,
                    defaults={
                        "public_role": "workshop_staff",
                        "status": "active",
                        "phone": f"09000002{index:03d}",
                        "organization_name": workshop.name,
                        "province": "تهران",
                        "city": "تهران",
                        "address": "تهران، نشانی آزمایشی تعمیرگاه",
                        "latitude": "35.6892000",
                        "longitude": "51.3890000",
                        "metadata": {"qa_account": True, "qa_internal_role": role},
                    },
                )
                membership, _ = OrganizationMembership.objects.update_or_create(
                    organization=workshop,
                    user=user,
                    defaults={
                        "role": role,
                        "status": "active",
                        "is_primary": True,
                        "is_internal_account": True,
                        "created_by": owner_user,
                    },
                )
                sync_membership_group(membership)
                if role == "technician":
                    reconcile_technician_membership_record(membership.pk, force_active=False)
                rows.append((username, f"workshop:{role}", workshop.pk))

            # Local regression scenario: one debtor and one repair assigned to
            # the invited technician. This makes accounting and technician
            # workflow immediately testable after a bare runserver.
            if sample_technician_user is not None:
                from decimal import Decimal
                from billing.models import AccountParty
                from customers.models import Customer
                from devices.models import Device
                from repairs.models import Repair, RepairIssueCost
                from technicians.models import Technician

                schema_name = operational_schema_for_organization(workshop)
                with tenant_schema_context(schema_name):
                    qa_customer, _ = Customer.all_objects.update_or_create(
                        organization=workshop,
                        phone="09009994500",
                        defaults={
                            "name": "QA مشتری بدهکار ۴۵۰ هزار",
                            "province": "تهران",
                            "city": "تهران",
                            "address": "تهران، نشانی آزمایشی ایران فیکسیت",
                            "map_address": "تهران، نشانی آزمایشی ایران فیکسیت",
                            "latitude": Decimal("35.6892000"),
                            "longitude": Decimal("51.3890000"),
                            "note": "سناریوی تست ثبت دریافت؛ داده واقعی نیست.",
                        },
                    )
                    party = AccountParty.all_objects.filter(
                        organization=workshop, phone=qa_customer.phone, kind="customer",
                        note__contains="QA receipt regression",
                    ).first()
                    if party is None:
                        party = AccountParty(
                            organization=workshop,
                            name=qa_customer.name,
                            phone=qa_customer.phone,
                            kind="customer",
                            opening_balance=Decimal("450000"),
                            note="QA receipt regression - synthetic local data",
                        )
                        party.save()
                    else:
                        changed = False
                        if party.name != qa_customer.name:
                            party.name = qa_customer.name
                            changed = True
                        if party.opening_balance != Decimal("450000"):
                            party.opening_balance = Decimal("450000")
                            changed = True
                        if changed:
                            party.save()

                    device, _ = Device.all_objects.update_or_create(
                        organization=workshop,
                        customer=qa_customer,
                        imei="",
                        defaults={"brand": "سامسونگ", "model": "A54", "marketing_name": "Galaxy A54"},
                    )
                    repair, _ = Repair.all_objects.update_or_create(
                        organization=workshop,
                        code="QA27400001",
                        defaults={
                            "device": device,
                            "problem": "سناریوی تست: دستگاه روشن می‌شود ولی نمایشگر نیاز به بررسی دارد.",
                            "status": "checking",
                            "repair_result": "pending",
                        },
                    )
                    technician = Technician.all_objects.filter(
                        organization=workshop, user=sample_technician_user
                    ).first()
                    if technician:
                        RepairIssueCost.all_objects.update_or_create(
                            organization=workshop,
                            repair=repair,
                            title="QA بررسی و تعمیر نمایشگر",
                            defaults={
                                "technician": technician,
                                "assigned_by": owner_user,
                                "technician_fee": Decimal("120000"),
                                "note": "سناریوی تست گردش کار تعمیرکار؛ داده واقعی نیست.",
                                "is_done": False,
                            },
                        )

            if options["include_superadmin"]:
                username = f"{PREFIX}superadmin"
                user, created_user = User.objects.get_or_create(username=username)
                user.first_name = "QA"
                user.last_name = "Superadmin"
                user.email = f"{username}@example.invalid"
                user.is_active = user.is_staff = user.is_superuser = True
                if created_user or options["reset_passwords"]:
                    user.set_password(password)
                user.save()
                AccountProfile.objects.update_or_create(
                    user=user,
                    defaults={
                        "public_role": "platform_admin",
                        "status": "active",
                        "phone": "09000009999",
                        "metadata": {"qa_account": True},
                    },
                )
                rows.append((username, "platform_admin/superuser", "-"))

        if int(options.get("verbosity", 1) or 0) > 0:
            self.stdout.write(self.style.SUCCESS(f"QA users ready. workshop_id={workshop.pk}"))
            self.stdout.write(
                f"Shared QA password: {password}"
                + (" (existing QA passwords reset)" if options["reset_passwords"] else " (used only for newly created QA users)")
            )
            for username, role, org_id in rows:
                self.stdout.write(f"{username:42} role={role:28} organization={org_id}")
            self.stdout.write(
                self.style.WARNING(
                    "Existing real superusers were not changed. Existing QA passwords are preserved unless --reset-passwords is provided; --reset removes only qa_iranfixit_* accounts."
                )
            )
