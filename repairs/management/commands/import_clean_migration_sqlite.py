import json
import sqlite3
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import connection as django_connection, transaction
from django.db.models import Max, Min
from django.utils import timezone
from django.utils.text import slugify

from billing.date_utils import parse_accounting_date
from billing.services.balances import rebuild_all_balances
from billing.services.summaries import rebuild_summary_range
from billing.models import AccountParty, CashBox, FinancialTransaction, Invoice
from customers.models import Customer
from devices.models import Device
from devices.imei import normalize_imei_for_storage
from repairs.models import Repair, RepairIssueCost, WorkshopProfile
from saas.models import AccountProfile, Organization, OrganizationMembership


MARKER = "clean-migration-bundle"


def decimal_value(value):
    try:
        return Decimal(str(value or "0"))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def parsed_json(value, fallback):
    try:
        return json.loads(value or "")
    except (TypeError, ValueError, json.JSONDecodeError):
        return fallback


def parsed_datetime(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return timezone.make_aware(dt) if timezone.is_naive(dt) else dt
    except (TypeError, ValueError):
        return None


class Command(BaseCommand):
    help = "Import a normalized IranFixit SQLite bundle into SQLite or schema-based PostgreSQL."

    def add_arguments(self, parser):
        parser.add_argument("source", type=str)
        parser.add_argument("--apply", action="store_true", help="Persist records. Without this flag only counts are shown.")

    def handle(self, *args, **options):
        source = Path(options["source"]).resolve()
        from django.conf import settings
        allowed_root = (Path(settings.BASE_DIR) / "imports").resolve()
        if allowed_root not in source.parents or not source.is_file():
            raise CommandError("Source must be an existing SQLite file inside the project imports directory.")
        with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as connection:
            connection.row_factory = sqlite3.Row
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            required = {"users", "organizations", "memberships", "customers", "devices", "repairs", "repair_issue_costs", "invoices", "financial_transactions"}
            missing = required - tables
            if missing:
                raise CommandError(f"Migration bundle is incomplete: {', '.join(sorted(missing))}")
            counts = {table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in sorted(required)}
            self.stdout.write(json.dumps(counts, ensure_ascii=False))
            if not options["apply"]:
                self.stdout.write(self.style.WARNING("Dry-run only. Use --apply to import."))
                return
            if getattr(settings, "USE_DJANGO_TENANTS", False):
                try:
                    from django_tenants.utils import tenant_context
                except ImportError as exc:
                    raise CommandError("django-tenants is required for schema-aware import.") from exc
                self._active_org_key = None
                self._import(connection, stop_after_shared=True)
                organization_keys = [row[0] for row in connection.execute(
                    "SELECT organization_key FROM organizations ORDER BY organization_key"
                )]
                for organization_key in organization_keys:
                    organization = Organization.objects.filter(metadata__migration_key=organization_key).first()
                    if not organization:
                        raise CommandError(f"Imported organization not found for {organization_key}.")
                    self.stdout.write(f"tenant {organization.schema_name}: {organization.name}")
                    with tenant_context(organization):
                        self._active_org_key = organization_key
                        self._import(connection)
                self._active_org_key = None
            else:
                self._active_org_key = None
                self._import(connection)

    def _rows(self, connection, table):
        organization_key = getattr(self, "_active_org_key", None)
        if not organization_key:
            return connection.execute(f'SELECT * FROM "{table}"')
        if table == "users":
            return connection.execute(
                'SELECT * FROM "users" WHERE user_key IN '
                '(SELECT user_key FROM memberships WHERE organization_key = ?) '
                'OR user_key IN (SELECT owner_user_key FROM organizations WHERE organization_key = ?)',
                [organization_key, organization_key],
            )
        if table in {"repair_issue_costs", "invoices"}:
            return connection.execute(
                f'SELECT * FROM "{table}" WHERE repair_key IN '
                '(SELECT repair_key FROM repairs WHERE organization_key = ?)',
                [organization_key],
            )
        if table in {"organizations", "memberships", "customers", "devices", "repairs", "financial_transactions"}:
            return connection.execute(
                f'SELECT * FROM "{table}" WHERE organization_key = ?',
                [organization_key],
            )
        return connection.execute(f'SELECT * FROM "{table}"')

    def _import(self, connection, *, stop_after_shared=False):
        user_map = {}
        org_map = {}
        customer_map = {}
        device_map = {}
        repair_map = {}
        invoice_map = {}

        self.stdout.write("1/8 users")
        with transaction.atomic():
            for row in self._rows(connection, "users"):
                phone = (row["phone"] or "").strip()
                if not phone:
                    continue
                profile = AccountProfile.objects.filter(phone=phone).select_related("user").first()
                user = profile.user if profile else User.objects.filter(username=phone).first()
                full_name = " ".join((row["full_name"] or "").split())
                first_name, _, last_name = full_name.partition(" ")
                if not user:
                    user = User(username=phone)
                    user.set_unusable_password()
                user.first_name = first_name[:150]
                user.last_name = last_name[:150]
                user.email = (row["email"] or "")[:254]
                user.is_active = bool(row["is_active"])
                user.save()
                roles = parsed_json(row["roles_json"], [])
                public_role = "workshop_owner" if 2 in roles else "individual"
                profile, _ = AccountProfile.objects.update_or_create(user=user, defaults={
                    "phone": phone,
                    "public_role": public_role,
                    "status": "active" if user.is_active else "suspended",
                    "must_change_password": bool(row["must_set_password"]),
                    "metadata": {"migration_key": row["user_key"], "source": MARKER, **parsed_json(row["metadata_json"], {})},
                })
                user_map[row["user_key"]] = user

        self.stdout.write("2/8 organizations")
        for row in self._rows(connection, "organizations"):
            owner = user_map.get(row["owner_user_key"])
            legacy_id = row["legacy_workshop_id"]
            slug = f"legacy-workshop-{legacy_id}"
            organization = Organization.objects.filter(metadata__migration_key=row["organization_key"]).first()
            if not organization:
                organization = Organization.objects.filter(slug=slug).first()
            # The normalized source may still contain two historical workshop
            # rows for the same owner. IranFixit intentionally permits only one
            # business workspace of each type per owner. Map every duplicate
            # source key to the already-created canonical organization so its
            # customers, devices, repairs and finance records are merged rather
            # than creating a second tenant or dropping data.
            duplicate_owner_organization = None
            if not organization and owner:
                duplicate_owner_organization = (
                    Organization.objects.filter(owner=owner, organization_type="workshop")
                    .order_by("id")
                    .first()
                )
            if duplicate_owner_organization:
                organization = duplicate_owner_organization
                metadata = dict(organization.metadata or {})
                source_keys = list(metadata.get("merged_migration_keys") or [])
                legacy_ids = list(metadata.get("merged_legacy_workshop_ids") or [])
                if row["organization_key"] not in source_keys:
                    source_keys.append(row["organization_key"])
                if legacy_id not in legacy_ids:
                    legacy_ids.append(legacy_id)
                metadata.update({
                    "source": MARKER,
                    "merged_migration_keys": source_keys,
                    "merged_legacy_workshop_ids": legacy_ids,
                })
                organization.metadata = metadata
                organization.save(update_fields=["metadata", "updated_at"])
                org_map[row["organization_key"]] = organization
                self.stdout.write(
                    self.style.WARNING(
                        f"  merged duplicate workspace {legacy_id} into {organization.name}"
                    )
                )
                continue
            if not organization:
                organization = Organization(slug=slug, schema_name=f"legacy_{legacy_id}")
            organization.name = (row["name"] or f"تعمیرگاه قدیمی {legacy_id}")[:180]
            organization.organization_type = "workshop"
            organization.status = row["status"] if row["status"] in dict(Organization.STATUS_CHOICES) else "active"
            organization.phone = (row["phone"] or "")[:20]
            organization.national_id = (row["national_id"] or "")[:20]
            organization.license_number = (row["license_number"] or "")[:80]
            organization.address = row["address"] or ""
            organization.postal_code = (row["postal_code"] or "")[:20]
            organization.latitude = decimal_value(row["latitude"]) or None
            organization.longitude = decimal_value(row["longitude"]) or None
            organization.metadata = {"migration_key": row["organization_key"], "legacy_workshop_id": legacy_id, "source": MARKER, **parsed_json(row["metadata_json"], {})}
            if owner and (not organization.owner_id or organization.owner_id == owner.id):
                organization.owner = owner
            organization.save()
            org_map[row["organization_key"]] = organization
            if not getattr(settings, "USE_DJANGO_TENANTS", False) or django_connection.schema_name != "public":
                WorkshopProfile.all_objects.update_or_create(organization=organization, defaults={
                    "name": organization.name,
                    "brand_name": organization.name,
                    "owner_name": owner.get_full_name() if owner else "",
                    "national_id": organization.national_id if len(organization.national_id) == 10 else "",
                    "license_number": organization.license_number if len(organization.license_number) == 10 else "",
                    "mobile": organization.phone,
                    "address": organization.address,
                    "postal_code": organization.postal_code,
                    "map_lat": organization.latitude,
                    "map_lng": organization.longitude,
                })

        self.stdout.write("3/8 memberships")
        imported_memberships = {}
        for row in self._rows(connection, "memberships"):
            user = user_map.get(row["user_key"])
            organization = org_map.get(row["organization_key"])
            if not user or not organization:
                continue
            role = row["role"] if row["role"] in dict(OrganizationMembership.ROLE_CHOICES) else "technician"
            status = row["status"] if row["status"] in dict(OrganizationMembership.STATUS_CHOICES) else "active"
            membership, _ = OrganizationMembership.objects.update_or_create(
                user=user, organization=organization,
                defaults={"role": role, "status": status, "is_primary": role == "owner"},
            )
            imported_memberships.setdefault(user.id, set()).add(organization.id)
        # A normalized bundle is authoritative for its users. Any stale active
        # workspace membership (such as the old Afzal membership) is removed.
        if getattr(self, "_active_org_key", None) is None:
            for user_id, organization_ids in imported_memberships.items():
                OrganizationMembership.objects.filter(user_id=user_id, status="active").exclude(organization_id__in=organization_ids).update(status="removed", is_primary=False)

        if stop_after_shared:
            self.stdout.write(self.style.SUCCESS(
                f"Shared import ready: users={len(user_map)}, organizations={len(org_map)}"
            ))
            return

        self.stdout.write("4/8 customers")
        existing_customers = {
            (item.organization_id, item.phone): item
            for item in Customer.all_objects.filter(note__contains=MARKER)
        }
        for index, row in enumerate(self._rows(connection, "customers"), 1):
            organization = org_map.get(row["organization_key"])
            if not organization:
                continue
            phone = (row["phone"] or "")[:20]
            customer = existing_customers.get((organization.id, phone))
            if not customer:
                customer = Customer.all_objects.create(
                    organization=organization, phone=phone,
                    name=(row["name"] or "مشتری قدیمی")[:200], shop_name=(row["shop_name"] or "")[:200],
                    national_id=(row["national_id"] or "")[:10], landline=(row["landline"] or "")[:30],
                    address=row["address"] or "", postal_code=(row["postal_code"] or "")[:20],
                    gender=row["gender"] if row["gender"] in dict(Customer.GENDER_CHOICES) else "male",
                    is_colleague=bool(row["is_colleague"]), source="other", tags="مهاجرت",
                    note=f"[{MARKER}:{row['customer_key']}]",
                )
                existing_customers[(organization.id, phone)] = customer
            customer_map[row["customer_key"]] = customer
            if index % 2000 == 0:
                self.stdout.write(f"  customers {index}")

        self.stdout.write("5/8 devices")
        existing_devices = {
            (item.organization_id, item.customer_id, item.imei, item.brand, item.model): item
            for item in Device.all_objects.select_related(None).all()
        }
        for index, row in enumerate(self._rows(connection, "devices"), 1):
            customer = customer_map.get(row["customer_key"])
            organization = org_map.get(row["organization_key"])
            if not customer or not organization:
                continue
            imei = normalize_imei_for_storage((row["imei"] or "")[:50])
            device_key = (organization.id, customer.id, imei, row["brand"], row["model"])
            device = existing_devices.get(device_key)
            if not device:
                device = Device.all_objects.create(
                    organization=organization, customer=customer, brand=(row["brand"] or "نامشخص")[:100],
                    model=(row["model"] or "نامشخص")[:100], imei=imei, tac=(row["tac"] or "")[:8],
                    technical_model=(row["technical_model"] or "")[:160], marketing_name=(row["marketing_name"] or "")[:160],
                )
                existing_devices[device_key] = device
            device_map[row["device_key"]] = device
            if index % 2000 == 0:
                self.stdout.write(f"  devices {index}")

        self.stdout.write("6/8 repairs")
        imported_repairs = {}
        for item in Repair.all_objects.filter(problem__contains=MARKER).select_related(None):
            match = item.problem.rsplit(f"[{MARKER}:", 1)
            if len(match) == 2:
                imported_repairs[match[1].split("]", 1)[0]] = item
        missing_repairs = []
        missing_dates = {}
        used_codes = set(Repair.all_objects.exclude(code__isnull=True).values_list("code", flat=True))
        repair_rows = list(self._rows(connection, "repairs"))
        for index, row in enumerate(repair_rows, 1):
            device = device_map.get(row["device_key"])
            organization = org_map.get(row["organization_key"])
            if not device or not organization:
                continue
            marker = f"[{MARKER}:{row['repair_key']}]"
            bundle_key = row["repair_key"]
            repair = imported_repairs.get(bundle_key)
            if repair:
                repair_map[bundle_key] = repair
                continue
            code_number = 7000000000 + int(row["legacy_reception_id"] or index)
            code = f"{code_number:010d}"
            while code in used_codes:
                code_number += 100000
                code = f"{code_number:010d}"
            used_codes.add(code)
            repair = Repair(
                organization=organization, device=device, code=code,
                problem=f"{row['problem'] or 'پذیرش قدیمی'}\n{marker}\nکد قدیمی: {row['legacy_code'] or '-'}",
                status=row["status"] if row["status"] in dict(Repair.STATUS) else "received",
                repair_result=row["result"] if row["result"] in dict(Repair.RESULT) else "pending",
                estimated_customer_cost=decimal_value(row["estimated_customer_cost"]),
                delivered_at=parsed_datetime(row["delivered_at"]),
            )
            if row["device_password_plaintext"]:
                repair.set_device_password(row["device_password_plaintext"], "legacy")
            missing_repairs.append(repair)
            missing_dates[bundle_key] = (parsed_datetime(row["created_at"]), parsed_datetime(row["updated_at"]), repair)
            repair_map[bundle_key] = repair
        Repair.all_objects.bulk_create(missing_repairs, batch_size=500)
        date_updates = []
        for bundle_key, (created, updated, repair) in missing_dates.items():
            if created: repair.created_at = created
            if updated: repair.updated_at = updated
            date_updates.append(repair)
        if date_updates:
            Repair.all_objects.bulk_update(date_updates, ["created_at", "updated_at", "delivered_at"], batch_size=300)

        self.stdout.write("7/8 repair costs and invoices")
        existing_cost_markers = set(RepairIssueCost.all_objects.filter(note__contains=MARKER).values_list("note", flat=True))
        new_costs = []
        for row in self._rows(connection, "repair_issue_costs"):
            repair = repair_map.get(row["repair_key"])
            if not repair:
                continue
            marker = f"[{MARKER}:{row['row_key']}]"
            if marker not in existing_cost_markers:
                new_costs.append(RepairIssueCost(
                    repair=repair, note=marker, organization=repair.organization, title=(row["title"] or "ایراد قدیمی")[:200],
                    part_buy_price=decimal_value(row["part_buy_price"]), technician_fee=decimal_value(row["technician_fee"]),
                    shop_profit=decimal_value(row["shop_profit"]), is_done=repair.repair_result == "success",
                ))
        RepairIssueCost.all_objects.bulk_create(new_costs, batch_size=500)
        existing_invoices = {item.repair_id: item for item in Invoice.all_objects.all()}
        new_invoices = []
        invoice_rows = list(self._rows(connection, "invoices"))
        for row in invoice_rows:
            repair = repair_map.get(row["repair_key"])
            if not repair:
                continue
            invoice = existing_invoices.get(repair.id)
            if not invoice:
                total_cost = max(decimal_value(row["total_cost"]), Decimal("0"))
                discount_amount = min(
                    max(decimal_value(row["discount_amount"]), Decimal("0")),
                    total_cost,
                )
                invoice = Invoice(
                    repair=repair, organization=repair.organization, total_cost=total_cost,
                    discount_amount=discount_amount,
                    deposit_amount=max(decimal_value(row["deposit_amount"]), Decimal("0")),
                    paid_amount=max(decimal_value(row["paid_amount"]), Decimal("0")),
                    is_paid=bool(row["is_paid"]), paid_at=parsed_datetime(row["paid_at"]),
                )
                new_invoices.append(invoice)
            invoice_map[row["invoice_key"]] = invoice
        Invoice.all_objects.bulk_create(new_invoices, batch_size=500)

        self.stdout.write("8/8 financial transactions")
        transaction_rows = list(self._rows(connection, "financial_transactions"))
        party_map = {}
        for party in AccountParty.all_objects.exclude(phone="").order_by("id"):
            party_map.setdefault((party.organization_id, party.phone), party)
        wanted_parties = {}
        for row in transaction_rows:
            organization = org_map.get(row["organization_key"])
            customer = customer_map.get(row["customer_key"])
            if organization and customer and (organization.id, customer.phone) not in party_map:
                wanted_parties[(organization.id, customer.phone)] = customer
        new_parties = [
            AccountParty(organization_id=org_id, phone=phone, name=customer.name[:160], kind="customer", note="مهاجرت کنترل‌شده")
            for (org_id, phone), customer in wanted_parties.items()
        ]
        AccountParty.all_objects.bulk_create(new_parties, batch_size=500)
        for party in new_parties:
            party_map[(party.organization_id, party.phone)] = party
        existing_documents = set(FinancialTransaction.all_objects.filter(document_number__contains=MARKER).values_list("document_number", flat=True))
        default_cash_boxes = {}
        for organization in {org.id: org for org in org_map.values() if org}.values():
            cash_box = CashBox.all_objects.filter(organization_id=organization.id, is_active=True, is_default=True).first()
            if not cash_box:
                cash_box = CashBox.all_objects.filter(organization_id=organization.id, is_active=True).order_by("id").first()
            if not cash_box:
                cash_box = CashBox.all_objects.create(
                    organization=organization,
                    title="صندوق اصلی (مهاجرت)",
                    opening_balance=Decimal("0"),
                    current_balance=Decimal("0"),
                    is_default=True,
                    is_active=True,
                )
            default_cash_boxes[organization.id] = cash_box
        new_transactions = []
        for index, row in enumerate(transaction_rows, 1):
            organization = org_map.get(row["organization_key"])
            if not organization:
                continue
            marker = f"[{MARKER}:{row['transaction_key']}]"
            customer = customer_map.get(row["customer_key"])
            party = party_map.get((organization.id, customer.phone)) if customer else None
            kind = row["kind"] if row["kind"] in dict(FinancialTransaction.KIND) else "expense"
            source_method = row["method"] if row["method"] in dict(FinancialTransaction.METHOD) else "cash"
            # The clean legacy bundle has no trustworthy bank FK. Do not create
            # a fake bank association for a card/transfer/gateway row.
            method = "cash" if source_method in {"card", "transfer", "gateway"} else source_method
            amount = decimal_value(row["amount"])
            if amount <= 0:
                continue
            document_date = (row["document_date"] or "")[:20]
            tx_date = parse_accounting_date(document_date, default=timezone.localdate)
            method_note = f" [روش مبدا={source_method}، بانک نامشخص]" if method != source_method else ""
            if marker not in existing_documents:
                new_transactions.append(FinancialTransaction(
                    organization=organization, document_number=marker, kind=kind, method=method,
                    amount=amount, party=party, invoice=invoice_map.get(row["invoice_key"]),
                    cash_box=default_cash_boxes.get(organization.id) if method == "cash" and kind in {"receipt", "payment", "expense", "purchase", "sale", "sale_return"} else None,
                    description=f"{(row['description'] or 'سند قدیمی')[:160]}{method_note} {marker}",
                    document_date=document_date, transaction_date=tx_date,
                ))
            if index % 3000 == 0:
                self.stdout.write(f"  transactions {index}")
        FinancialTransaction.all_objects.bulk_create(new_transactions, batch_size=500)

        # bulk_create intentionally bypasses model hooks; rebuild every derived
        # balance/summary from the imported immutable ledger before returning.
        touched_organizations = sorted({org.id for org in org_map.values() if org})
        for organization_id in touched_organizations:
            rebuild_all_balances(organization_id=organization_id, write=True)
            tx_range = FinancialTransaction.all_objects.filter(organization_id=organization_id).aggregate(
                date_from=Min("transaction_date"), date_to=Max("transaction_date")
            )
            if tx_range.get("date_from") and tx_range.get("date_to"):
                rebuild_summary_range(
                    tx_range["date_from"], tx_range["date_to"], organization_id=organization_id, write=True
                )

        self.stdout.write(self.style.SUCCESS(
            f"Imported users={len(user_map)}, organizations={len(org_map)}, customers={len(customer_map)}, "
            f"devices={len(device_map)}, repairs={len(repair_map)}, invoices={len(invoice_map)}"
        ))
