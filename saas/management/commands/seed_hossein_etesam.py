from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from billing.models import AccountParty
from customers.models import Customer
from repairs.legacy_import_models import LegacyImportMapping
from saas.models import AccountProfile, Organization, OrganizationMembership
from saas.services import (
    operational_schema_for_organization,
    public_schema_context,
    sync_membership_group,
    tenant_schema_context,
)
from technicians.models import Technician


PHONE = "09391633608"
FIRST_NAME = "حسین"
LAST_NAME = "اعتصام"
NATIONAL_CODE = "1263562272"
CONFLICTING_NATIONAL_CODE = "1250633311"
PROVINCE = "اصفهان"
CITY = "کاشان"
ADDRESS = "کاشان خ شهید رجایی پاساژ سیف پلاک 4"
POSTAL_CODE = "8713753577"
LATITUDE = Decimal("33.9890300")
LONGITUDE = Decimal("51.4473010")
LEGACY_PERSON_KEY = "P003152"
LEGACY_WORKSHOP_ID = 1
WORKSHOP_NAME = "سونی تل"
WORKSHOP_PHONE = "09357603886"
SOURCE_SYSTEM = "iranfix_legacy"


LOCAL_RULES = {
    "version": 1,
    "identity": {
        "primary_merge_key": "mobile",
        "different_mobile_never_auto_merge_by_national_id": True,
    },
    "device": {
        "imei_source": "receptions.board_num",
        "valid_imei_dedup": True,
    },
    "invoice": {"source_of_truth": "deliveries"},
    "finance": {
        "amount_positive": True,
        "immutable": True,
        "balance_recalculate_from_transactions": True,
        "preserve_legacy_accounts_separately": True,
        "avoid_deposit_double_count": True,
    },
    "skip": ["union_data", "legacy_email", "reception_images", "device_password"],
}


class Command(BaseCommand):
    help = (
        "Seed Hossein Etesam as the owner of the bundled SonyTel workshop and, in local development, "
        "import the complete SonyTel reception/accounting snapshot exactly once."
    )

    def add_arguments(self, parser):
        parser.add_argument("--password", default="", help="Password used only when the auth user must be created.")
        parser.add_argument("--profile-only", action="store_true", help="Link the account/workshop without importing the bundled Legacy snapshot.")
        parser.add_argument("--force-import", action="store_true", help="Re-run the idempotent Legacy importer even when the local completion marker exists.")
        parser.add_argument("--allow-production", action="store_true")

    def handle(self, *args, **options):
        if getattr(settings, "IS_PRODUCTION", False) and not options["allow_production"]:
            raise CommandError("Refusing to seed the SonyTel reference workshop in production without --allow-production.")
        if getattr(settings, "IS_PRODUCTION", False) and not options["profile_only"]:
            raise CommandError("Bundled local Legacy data import is not allowed in production; use the audited production migration workflow.")

        user, profile, workshop, created_user = self._link_owner(password=options["password"] or "IranFixit1405!")

        imported = False
        if not options["profile_only"]:
            imported = self._import_snapshot_if_needed(workshop, force=bool(options["force_import"]))

        linkage = self._link_legacy_operational_identity(user, workshop)
        action = "created" if created_user else "updated"
        self.stdout.write(self.style.SUCCESS(
            f"Hossein Etesam workshop account {action}: username={PHONE}, role=workshop_owner, "
            f"organization_id={workshop.pk}, technician_id={linkage['technician_id'] or '-'}, "
            f"customer_id={linkage['customer_id'] or '-'}, legacy_import={'done' if imported else 'already-ready/profile-only'}"
        ))
        if created_user:
            self.stdout.write(f"Local login password: {options['password'] or 'IranFixit1405!'}")
        self.stdout.write(self.style.WARNING(
            "Legacy national-code conflict is preserved for review: canonical 1263562272 vs source 1250633311."
        ))

    def _link_owner(self, *, password):
        User = get_user_model()
        created_user = False
        with public_schema_context(), transaction.atomic():
            profile = AccountProfile.objects.select_related("user").filter(phone=PHONE).order_by("id").first()
            username_user = User.objects.filter(username=PHONE).first()
            user = profile.user if profile else username_user
            if profile and username_user and username_user.pk != profile.user_id:
                raise CommandError("Conflicting local users exist for 09391633608; resolve them before seeding.")
            if user and user.is_superuser:
                raise CommandError("09391633608 belongs to a superuser; refusing to convert a privileged account into a workshop owner.")
            if user is None:
                user = User.objects.create_user(
                    username=PHONE,
                    password=password,
                    first_name=FIRST_NAME,
                    last_name=LAST_NAME,
                )
                created_user = True
            else:
                changed = []
                for field, value in (("first_name", FIRST_NAME), ("last_name", LAST_NAME), ("is_active", True)):
                    if getattr(user, field) != value:
                        setattr(user, field, value)
                        changed.append(field)
                if changed:
                    user.save(update_fields=changed)

            workshop = (
                Organization.objects.filter(
                    organization_type=Organization.TYPE_WORKSHOP,
                    metadata__legacy_iranfix__workshop_id=LEGACY_WORKSHOP_ID,
                ).order_by("id").first()
                or Organization.objects.filter(
                    organization_type=Organization.TYPE_WORKSHOP,
                    owner=user,
                ).order_by("id").first()
                or Organization.objects.filter(
                    organization_type=Organization.TYPE_WORKSHOP,
                    is_default=True,
                ).order_by("id").first()
                or Organization.objects.filter(organization_type=Organization.TYPE_WORKSHOP).order_by("id").first()
            )
            if workshop is None:
                workshop = Organization.objects.create(
                    name=WORKSHOP_NAME,
                    slug="sony-tel",
                    organization_type=Organization.TYPE_WORKSHOP,
                    owner=user,
                    status="active",
                    phone=WORKSHOP_PHONE,
                    province=PROVINCE,
                    city=CITY,
                    address=ADDRESS,
                    postal_code=POSTAL_CODE,
                    latitude=LATITUDE,
                    longitude=LONGITUDE,
                    is_default=True,
                    metadata={"legacy_iranfix": {"source_system": SOURCE_SYSTEM, "workshop_id": LEGACY_WORKSHOP_ID}},
                )
            else:
                metadata = dict(workshop.metadata or {})
                metadata["legacy_iranfix"] = {"source_system": SOURCE_SYSTEM, "workshop_id": LEGACY_WORKSHOP_ID}
                workshop.name = WORKSHOP_NAME
                workshop.owner = user
                workshop.status = "active"
                workshop.phone = WORKSHOP_PHONE
                workshop.province = PROVINCE
                workshop.city = CITY
                workshop.address = ADDRESS
                workshop.postal_code = POSTAL_CODE
                workshop.latitude = LATITUDE
                workshop.longitude = LONGITUDE
                workshop.metadata = metadata
                workshop.save(update_fields=[
                    "name", "owner", "status", "phone", "province", "city", "address", "postal_code",
                    "latitude", "longitude", "metadata", "updated_at",
                ])

            metadata = dict(getattr(profile, "metadata", {}) or {})
            metadata.update({
                "legacy_source": "IranFix_Staging_SonyTel_v1_inspect",
                "legacy_person_key": LEGACY_PERSON_KEY,
                "legacy_workshop_id": LEGACY_WORKSHOP_ID,
                "legacy_roles": ["workshop_owner", "technician", "customer"],
                "legacy_needs_review": True,
                "legacy_review_reason": "national_id_conflict",
                "legacy_conflicting_national_codes": [NATIONAL_CODE, CONFLICTING_NATIONAL_CODE],
                "location_source": "legacy_workshop_address_exact_match",
                "local_reference_account": True,
            })
            defaults = {
                "public_role": "workshop_owner",
                "status": "active",
                "phone": PHONE,
                "national_code": NATIONAL_CODE,
                "province": PROVINCE,
                "city": CITY,
                "address": ADDRESS,
                "postal_code": POSTAL_CODE,
                "latitude": LATITUDE,
                "longitude": LONGITUDE,
                "organization_name": WORKSHOP_NAME,
                "verification_note": (
                    "مالک تعمیرگاه سونی تل در داده مهاجرتی. person_key=P003152؛ کد ملی canonical برابر 1263562272 است، "
                    "اما منبع Legacy دیگری 1250633311 ثبت کرده و نیازمند بازبینی انسانی است."
                ),
                "metadata": metadata,
                "must_change_password": False,
            }
            if profile is None:
                profile = AccountProfile.objects.create(user=user, **defaults)
            else:
                for field, value in defaults.items():
                    setattr(profile, field, value)
                profile.save(update_fields=[*defaults.keys(), "updated_at"])

            membership, _ = OrganizationMembership.objects.update_or_create(
                organization=workshop,
                user=user,
                defaults={
                    "role": "owner",
                    "status": "active",
                    "is_primary": True,
                    "is_internal_account": False,
                    "created_by": user,
                },
            )
            sync_membership_group(membership)
        return user, profile, workshop, created_user

    def _source_paths(self):
        root = Path(settings.BASE_DIR) / ".local_migration_input" / "IranFix_Staging_SonyTel_v1_inspect"
        db_path = root / "iranfix_staging.sqlite3"
        return root, db_path

    def _import_snapshot_if_needed(self, workshop, *, force=False):
        source_root, db_path = self._source_paths()
        if not db_path.is_file():
            self.stdout.write(self.style.WARNING(
                "Bundled SonyTel staging database was not found; workshop ownership was linked, but Legacy rows were not imported."
            ))
            return False
        source_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
        with public_schema_context():
            current = Organization.objects.get(pk=workshop.pk)
            marker = dict((current.metadata or {}).get("local_sonytel_import") or {})
            if not force and marker.get("source_sha256") == source_sha and marker.get("completed") is True:
                return False

        # The production importer validates the same source. For local bootstrap
        # we supply the audited v1 rules in a temporary file; the XLSX mapping is
        # provenance-only and is explicitly waived by a development-only flag.
        with tempfile.TemporaryDirectory(prefix="iranfixit-sonytel-bootstrap-") as temp_dir:
            rules_path = Path(temp_dir) / "IranFix_Migration_Rules_v1.json"
            rules_path.write_text(json.dumps(LOCAL_RULES, ensure_ascii=False, indent=2), encoding="utf-8")
            from io import StringIO
            command_output = StringIO()
            call_command(
                "import_legacy_iranfix",
                source=str(source_root),
                commit=True,
                organization_id=workshop.pk,
                rules=str(rules_path),
                local_bootstrap_no_mapping=True,
                stdout=command_output,
                stderr=command_output,
                verbosity=0,
            )

        expected = self._source_expected_counts(db_path)
        schema_name = operational_schema_for_organization(workshop)
        with tenant_schema_context(schema_name):
            actual = {
                "devices": LegacyImportMapping.objects.filter(
                    organization=workshop, source_system=SOURCE_SYSTEM, entity_type="device"
                ).count(),
                "repairs": LegacyImportMapping.objects.filter(
                    organization=workshop, source_system=SOURCE_SYSTEM, entity_type="repair"
                ).count(),
                "faults": LegacyImportMapping.objects.filter(
                    organization=workshop, source_system=SOURCE_SYSTEM, entity_type="fault"
                ).count(),
                "invoices": LegacyImportMapping.objects.filter(
                    organization=workshop, source_system=SOURCE_SYSTEM, entity_type="invoice"
                ).count(),
                "repair_accessories": LegacyImportMapping.objects.filter(
                    organization=workshop, source_system=SOURCE_SYSTEM, entity_type="repair_accessory"
                ).count(),
                "financial_accounts": LegacyImportMapping.objects.filter(
                    organization=workshop, source_system=SOURCE_SYSTEM, entity_type="financial_account"
                ).count(),
                "financial_transactions": LegacyImportMapping.objects.filter(
                    organization=workshop, source_system=SOURCE_SYSTEM, entity_type="financial_transaction"
                ).count(),
            }
        if actual != expected:
            raise CommandError(f"SonyTel post-import reconciliation failed: expected={expected}, actual={actual}")

        with public_schema_context(), transaction.atomic():
            current = Organization.objects.select_for_update().get(pk=workshop.pk)
            metadata = dict(current.metadata or {})
            metadata["local_sonytel_import"] = {
                "completed": True,
                "source_sha256": source_sha,
                **actual,
            }
            current.metadata = metadata
            current.save(update_fields=["metadata", "updated_at"])
        self.stdout.write(self.style.SUCCESS(
            f"SonyTel Legacy snapshot imported: devices={actual['devices']}, repairs={actual['repairs']}, "
            f"faults={actual['faults']}, invoices={actual['invoices']}, financial_accounts={actual['financial_accounts']}, "
            f"financial_transactions={actual['financial_transactions']}"
        ))
        return True

    @staticmethod
    def _source_expected_counts(db_path):
        db = sqlite3.connect(str(db_path))
        try:
            devices = db.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
            repairs = db.execute("SELECT COUNT(*) FROM repairs").fetchone()[0]
            faults = db.execute("SELECT COUNT(*) FROM repair_faults").fetchone()[0]
            invoices = db.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
            accessories = db.execute("SELECT COUNT(*) FROM repair_accessories").fetchone()[0]
            accounts = db.execute("SELECT COUNT(*) FROM financial_accounts").fetchone()[0]
            transactions = db.execute(
                "SELECT COUNT(*) FROM financial_transactions t "
                "JOIN financial_accounts a ON a.account_key=t.account_key "
                "WHERE t.amount>0 AND ABS(t.signed_receivable_effect)=t.amount"
            ).fetchone()[0]
            return {
                "devices": int(devices),
                "repairs": int(repairs),
                "faults": int(faults),
                "invoices": int(invoices),
                "repair_accessories": int(accessories),
                "financial_accounts": int(accounts),
                "financial_transactions": int(transactions),
            }
        finally:
            db.close()

    def _link_legacy_operational_identity(self, user, workshop):
        schema_name = operational_schema_for_organization(workshop)
        customer_id = technician_id = party_id = None
        with tenant_schema_context(schema_name), transaction.atomic():
            customer = Customer.all_objects.filter(organization=workshop, phone=PHONE).order_by("id").first()
            if customer:
                customer_id = customer.pk
                # This is a real dual-role Legacy identity: owner/technician and
                # customer. Keep the customer history; do not convert it into a
                # synthetic owner ledger.
                changed = []
                for field, value in (
                    ("name", f"{FIRST_NAME} {LAST_NAME}"),
                    ("national_id", NATIONAL_CODE),
                    ("postal_code", POSTAL_CODE),
                    ("province", PROVINCE),
                    ("city", CITY),
                    ("address", ADDRESS),
                    ("map_address", ADDRESS),
                    ("latitude", LATITUDE),
                    ("longitude", LONGITUDE),
                ):
                    if getattr(customer, field) != value:
                        setattr(customer, field, value)
                        changed.append(field)
                if changed:
                    customer.save(update_fields=[*changed, "updated_at"])

            technician = Technician.all_objects.filter(organization=workshop, phone=PHONE).order_by("id").first()
            if technician:
                technician.user = user
                technician.username = user.username
                technician.name = f"{FIRST_NAME} {LAST_NAME}"
                technician.national_id = NATIONAL_CODE
                technician.status = "active"
                technician.employment_type = "owner"
                technician.address = ADDRESS
                technician.province = PROVINCE
                technician.city = CITY
                technician.latitude = LATITUDE
                technician.longitude = LONGITUDE
                technician.note = (
                    (technician.note or "").strip()
                    + "\n[account-link] مالک تعمیرگاه سونی تل؛ user=09391633608; legacy person=P003152."
                ).strip()
                technician.save(update_fields=[
                    "user", "username", "name", "national_id", "status", "employment_type",
                    "address", "province", "city", "latitude", "longitude", "note", "updated_at",
                ])
                technician_id = technician.pk

            party = AccountParty.all_objects.filter(
                organization=workshop,
                phone=PHONE,
                kind="customer",
            ).order_by("id").first()
            if party:
                party_id = party.pk
        return {"customer_id": customer_id, "technician_id": technician_id, "party_id": party_id}
