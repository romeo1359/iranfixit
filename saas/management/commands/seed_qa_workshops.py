from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from saas.models import AccountProfile, Organization, OrganizationMembership
from saas.services import (
    approve_profile_on_public_schema,
    operational_schema_for_organization,
    public_schema_context,
    reconcile_technician_membership_record,
    reconcile_workshop_owner_technician,
    sync_membership_group,
    tenant_schema_context,
)


PREFIX = "qa_iranfixit_shop_"
INTERNAL_ROLES = (
    ("secretary", "منشی"),
    ("technician", "تعمیرکار داخلی"),
    ("accountant", "حسابدار"),
    ("reception", "پذیرش"),
)
WORKSHOP_FIXTURES = (
    ("تهران", "تهران", "پذیرش مرکزی تهران", "received"),
    ("اصفهان", "اصفهان", "تعمیرگاه نقش جهان", "checking"),
    ("فارس", "شیراز", "مرکز تعمیرات زند", "repairing"),
    ("آذربایجان شرقی", "تبریز", "تعمیرگاه شهریار", "waiting_part"),
    ("خراسان رضوی", "مشهد", "مرکز تعمیرات توس", "done"),
)


class Command(BaseCommand):
    help = (
        "Create isolated QA workshops with owner + secretary/internal technician/"
        "accountant/reception users and one repair in different workflow states."
    )

    def add_arguments(self, parser):
        parser.add_argument("--count", type=int, default=5, help="Number of QA workshops to ensure (1..5).")
        parser.add_argument("--password", default="123456", help="Password used only for newly created QA users.")
        parser.add_argument(
            "--reset-passwords",
            action="store_true",
            help="Explicitly reset passwords of these qa_iranfixit_shop_* accounts to --password.",
        )
        parser.add_argument("--allow-production", action="store_true", help="Required if settings.IS_PRODUCTION is true.")

    def handle(self, *args, **options):
        if getattr(settings, "IS_PRODUCTION", False) and not options["allow_production"]:
            raise CommandError("Refusing to seed QA workshops in production without --allow-production.")
        count = max(1, min(int(options["count"] or 5), len(WORKSHOP_FIXTURES)))
        password = str(options["password"] or "123456")
        reset_passwords = bool(options["reset_passwords"])
        User = get_user_model()
        rows = []

        for workshop_index, (province, city, workshop_name, repair_status) in enumerate(WORKSHOP_FIXTURES[:count], start=1):
            owner_username = f"{PREFIX}{workshop_index}_owner"
            owner_phone = f"09191{workshop_index:06d}"
            with public_schema_context(), transaction.atomic():
                owner, owner_created = User.objects.get_or_create(username=owner_username)
                owner.first_name = "مالک"
                owner.last_name = f"آزمایشی {city}"
                owner.email = f"{owner_username}@example.invalid"
                owner.is_active = True
                if owner_created or reset_passwords:
                    owner.set_password(password)
                owner.save()
                owner_profile, _ = AccountProfile.objects.update_or_create(
                    user=owner,
                    defaults={
                        "public_role": "workshop_owner",
                        "status": "active",
                        "phone": owner_phone,
                        "organization_name": workshop_name,
                        "province": province,
                        "city": city,
                        "address": f"{city}، نشانی کاملاً آزمایشی ایران فیکسیت",
                        "metadata": {"qa_account": True, "qa_workshop_index": workshop_index},
                    },
                )
                organization = Organization.objects.filter(
                    owner=owner,
                    organization_type=Organization.TYPE_WORKSHOP,
                    status__in=["pending", "trial", "active"],
                ).first()
                if organization is None:
                    organization = approve_profile_on_public_schema(owner_profile, approved_by=None)
                else:
                    OrganizationMembership.objects.update_or_create(
                        organization=organization,
                        user=owner,
                        defaults={
                            "role": "owner",
                            "status": "active",
                            "is_primary": True,
                            "is_internal_account": False,
                            "created_by": None,
                        },
                    )
                organization.name = workshop_name
                organization.province = province
                organization.city = city
                organization.phone = owner_phone
                organization.address = f"{city}، نشانی کاملاً آزمایشی ایران فیکسیت"
                organization.save(update_fields=["name", "province", "city", "phone", "address", "updated_at"])

                internal_users = {}
                for role_index, (role, role_label) in enumerate(INTERNAL_ROLES, start=1):
                    username = f"{PREFIX}{workshop_index}_{role}"
                    phone = f"09192{workshop_index:02d}{role_index:04d}"
                    user, created = User.objects.get_or_create(username=username)
                    user.first_name = role_label.replace(" داخلی", "")
                    user.last_name = f"آزمایشی {city}"
                    user.email = f"{username}@example.invalid"
                    user.is_active = True
                    if created or reset_passwords:
                        user.set_password(password)
                    user.save()
                    AccountProfile.objects.update_or_create(
                        user=user,
                        defaults={
                            "public_role": "workshop_staff",
                            "status": "active",
                            "phone": phone,
                            "organization_name": organization.name,
                            "province": province,
                            "city": city,
                            "address": organization.address,
                            "metadata": {
                                "qa_account": True,
                                "qa_workshop_index": workshop_index,
                                "qa_internal_role": role,
                            },
                        },
                    )
                    membership, _ = OrganizationMembership.objects.update_or_create(
                        organization=organization,
                        user=user,
                        defaults={
                            "role": role,
                            "status": "active",
                            "is_primary": True,
                            "is_internal_account": True,
                            "created_by": owner,
                        },
                    )
                    sync_membership_group(membership)
                    if role == "technician":
                        result = reconcile_technician_membership_record(membership.pk, force_active=False)
                        if not result.get("ok"):
                            raise CommandError(
                                f"Could not create internal technician for QA workshop {organization.pk}: {result.get('status')}"
                            )
                    internal_users[role] = user
                    rows.append((organization.name, username, role_label))

            owner_tech_result = reconcile_workshop_owner_technician(organization.id)
            if not owner_tech_result.get("ok"):
                raise CommandError(f"Could not create owner technician for QA workshop {organization.pk}.")

            # Add one synthetic repair in a distinct lifecycle state so list,
            # technician, accounting and cross-workshop flows are testable.
            from customers.models import Customer
            from devices.models import Device
            from repairs.models import Repair, RepairIssueCost
            from technicians.models import Technician

            schema_name = operational_schema_for_organization(organization)
            with tenant_schema_context(schema_name), transaction.atomic():
                customer_phone = f"09193{workshop_index:06d}"
                customer, _ = Customer.all_objects.update_or_create(
                    organization=organization,
                    phone=customer_phone,
                    defaults={
                        "name": f"مشتری آزمایشی {city}",
                        "province": province,
                        "city": city,
                        "address": "داده آزمایشی برای بررسی روندها",
                        "note": "QA synthetic customer - not real data",
                    },
                )
                device, _ = Device.all_objects.update_or_create(
                    organization=organization,
                    customer=customer,
                    imei=f"35678901{workshop_index:07d}"[:15],
                    defaults={
                        "device_type": "mobile",
                        "brand": "Samsung",
                        "model": "S21 Ultra 5G",
                        "marketing_name": "Galaxy S21 Ultra 5G",
                    },
                )
                repair_code = f"QA289{workshop_index:05d}"
                repair_result = "success" if repair_status == "done" else "pending"
                repair, _ = Repair.all_objects.update_or_create(
                    organization=organization,
                    code=repair_code,
                    defaults={
                        "device": device,
                        "problem": f"سناریوی QA {city}: بررسی نمایشگر و شارژ؛ وضعیت اولیه {repair_status}.",
                        "status": repair_status,
                        "repair_result": repair_result,
                        "estimated_customer_cost": Decimal("1800000") + Decimal(workshop_index * 150000),
                        "estimated_workshop_cost": Decimal("1200000") + Decimal(workshop_index * 100000),
                    },
                )
                internal_technician = Technician.all_objects.filter(
                    organization=organization,
                    user=internal_users["technician"],
                    status="active",
                    employment_type="inhouse",
                ).first()
                RepairIssueCost.all_objects.update_or_create(
                    organization=organization,
                    repair=repair,
                    title="مشکل نمایشگر",
                    defaults={
                        "technician": internal_technician,
                        "assigned_by": owner,
                        "technician_fee": Decimal("350000"),
                        "shop_profit": Decimal("250000"),
                        "part_buy_price": Decimal("700000"),
                        "part_profit": Decimal("180000"),
                        "is_done": repair_status == "done",
                        "note": "ردیف کاملاً آزمایشی برای تست گردش تعمیر.",
                    },
                )

            rows.append((organization.name, owner_username, "مالک / تعمیرکار پیش‌فرض"))

        if int(options.get("verbosity", 1) or 0) > 0:
            self.stdout.write(self.style.SUCCESS(f"QA workshops ready: {count}"))
            self.stdout.write(
                f"Password for newly created QA workshop users: {password}"
                + (" (existing QA workshop passwords reset)" if reset_passwords else " (existing passwords preserved)")
            )
            for workshop_name, username, role_label in rows:
                self.stdout.write(f"{workshop_name:28} {username:42} {role_label}")
            self.stdout.write(self.style.WARNING("Only qa_iranfixit_shop_* test identities are managed by this command."))
