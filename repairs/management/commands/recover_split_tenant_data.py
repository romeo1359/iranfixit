from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, models, transaction
from django.db.models import Q
from django.utils import timezone

from billing.models import (
    AccountParty,
    BankAccount,
    CardReader,
    ExpenseCategory,
    FinancialTransaction,
    FiscalYear,
    Invoice,
    IranianBank,
    PaymentGatewaySetting,
    PaymentTransaction,
    PettyCashFund,
)
from customers.models import Customer
from devices.models import Device
from repairs.legacy_import_models import LegacyImportMapping
from repairs.models import (
    AIRepairGuidance,
    CustomerRepairRequest,
    InventoryMovement,
    Repair,
    RepairAccessory,
    RepairAttachment,
    RepairFeedback,
    RepairIssueCost,
    RepairNotification,
    RepairWarranty,
    WarrantyClaim,
    WarrantyPlan,
    WarrantyRenewal,
)
from saas.models import Organization, TenantOwnedModel
from saas.services import public_schema_context, tenant_schema_context
from technicians.models import Technician


SOURCE_SYSTEM = "split_schema_recovery_v1"


class Command(BaseCommand):
    help = (
        "Recover recent workshop rows accidentally written to the default tenant "
        "schema after the workshop received a dedicated operational schema. "
        "The default mode is a transactional dry-run."
    )

    def add_arguments(self, parser):
        parser.add_argument("--organization-id", action="append", type=int, required=True)
        parser.add_argument("--source-schema", default="iranfixit_default")
        parser.add_argument("--since-days", type=int, default=6)
        parser.add_argument("--commit", action="store_true")

    @staticmethod
    def _schema_exists(schema_name):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name=%s)",
                [schema_name],
            )
            return bool(cursor.fetchone()[0])

    @staticmethod
    def _rows(model, queryset):
        fields = [field.attname for field in model._meta.concrete_fields]
        return list(queryset.values(*fields))

    def _collect(self, organization_id, source_schema, cutoff):
        with tenant_schema_context(source_schema):
            # The operational ledger in the shared schema is the workshop's
            # live (non-Legacy) accounting history.  Move it as one unit so a
            # six-day repair recovery cannot leave parties with a partial
            # balance or transactions pointing at hidden invoices.
            recent_transactions = FinancialTransaction.all_objects.filter(
                organization_id=organization_id,
            )
            transaction_rows = self._rows(FinancialTransaction, recent_transactions)
            linked_invoice_ids = {row["invoice_id"] for row in transaction_rows if row.get("invoice_id")}
            linked_issue_ids = {row["repair_issue_cost_id"] for row in transaction_rows if row.get("repair_issue_cost_id")}

            repair_ids = set(
                Repair.all_objects.filter(
                    organization_id=organization_id,
                    created_at__gte=cutoff,
                ).values_list("id", flat=True)
            )
            if linked_invoice_ids:
                repair_ids.update(
                    Invoice.all_objects.filter(
                        organization_id=organization_id,
                        id__in=linked_invoice_ids,
                    ).values_list("repair_id", flat=True)
                )
            if linked_issue_ids:
                repair_ids.update(
                    RepairIssueCost.all_objects.filter(
                        organization_id=organization_id,
                        id__in=linked_issue_ids,
                    ).values_list("repair_id", flat=True)
                )

            repair_rows = self._rows(
                Repair,
                Repair.all_objects.filter(organization_id=organization_id, id__in=repair_ids).order_by("id"),
            )
            device_ids = {row["device_id"] for row in repair_rows if row.get("device_id")}
            device_rows = self._rows(
                Device,
                Device.all_objects.filter(organization_id=organization_id, id__in=device_ids).order_by("id"),
            )
            customer_ids = {row["customer_id"] for row in device_rows if row.get("customer_id")}

            issue_rows = self._rows(
                RepairIssueCost,
                RepairIssueCost.all_objects.filter(
                    organization_id=organization_id,
                ).filter(Q(repair_id__in=repair_ids) | Q(id__in=linked_issue_ids)).order_by("id"),
            )
            issue_ids = {row["id"] for row in issue_rows}
            technician_ids = {row["technician_id"] for row in issue_rows if row.get("technician_id")}

            invoice_rows = self._rows(
                Invoice,
                Invoice.all_objects.filter(organization_id=organization_id, repair_id__in=repair_ids).order_by("id"),
            )
            invoice_ids = {row["id"] for row in invoice_rows}
            # Include all finance entries attached to the recovered repairs even
            # if their timestamp was normalized by an old workflow.
            extra_transaction_rows = self._rows(
                FinancialTransaction,
                FinancialTransaction.all_objects.filter(organization_id=organization_id).filter(
                    Q(invoice_id__in=invoice_ids) | Q(repair_issue_cost_id__in=issue_ids)
                ).order_by("id"),
            )
            transaction_by_id = {row["id"]: row for row in transaction_rows}
            transaction_by_id.update({row["id"]: row for row in extra_transaction_rows})
            transaction_rows = [transaction_by_id[key] for key in sorted(transaction_by_id)]

            warranty_rows = self._rows(
                RepairWarranty,
                RepairWarranty.all_objects.filter(organization_id=organization_id, repair_id__in=repair_ids).order_by("id"),
            )
            warranty_ids = {row["id"] for row in warranty_rows}
            warranty_plan_ids = {row["plan_id"] for row in warranty_rows if row.get("plan_id")}

            payment_rows = self._rows(
                PaymentTransaction,
                PaymentTransaction.all_objects.filter(organization_id=organization_id, repair_id__in=repair_ids).order_by("id"),
            )
            gateway_ids = {row["gateway_setting_id"] for row in payment_rows if row.get("gateway_setting_id")}

            bank_ids = {row["bank_id"] for row in transaction_rows if row.get("bank_id")}
            card_reader_ids = {row["card_reader_id"] for row in transaction_rows if row.get("card_reader_id")}
            party_ids = {row["party_id"] for row in transaction_rows if row.get("party_id")}
            petty_ids = {row["petty_cash_id"] for row in transaction_rows if row.get("petty_cash_id")}
            expense_ids = {row["expense_category_id"] for row in transaction_rows if row.get("expense_category_id")}
            fiscal_ids = {row["fiscal_year_id"] for row in transaction_rows if row.get("fiscal_year_id")}
            bank_ids.update(
                CardReader.all_objects.filter(
                    organization_id=organization_id,
                    id__in=card_reader_ids,
                ).values_list("bank_id", flat=True)
            )
            bank_ref_ids = set(
                BankAccount.all_objects.filter(
                    organization_id=organization_id,
                    id__in=bank_ids,
                ).exclude(bank_ref_id=None).values_list("bank_ref_id", flat=True)
            )

            selections = OrderedDict([
                (Customer, self._rows(Customer, Customer.all_objects.filter(organization_id=organization_id, id__in=customer_ids).order_by("id"))),
                (Technician, self._rows(Technician, Technician.all_objects.filter(organization_id=organization_id, id__in=technician_ids).order_by("id"))),
                (IranianBank, self._rows(IranianBank, IranianBank.objects.filter(id__in=bank_ref_ids).order_by("id"))),
                (BankAccount, self._rows(BankAccount, BankAccount.all_objects.filter(organization_id=organization_id, id__in=bank_ids).order_by("id"))),
                (CardReader, self._rows(CardReader, CardReader.all_objects.filter(organization_id=organization_id, id__in=card_reader_ids).order_by("id"))),
                (AccountParty, self._rows(AccountParty, AccountParty.all_objects.filter(organization_id=organization_id, id__in=party_ids).order_by("id"))),
                (PettyCashFund, self._rows(PettyCashFund, PettyCashFund.all_objects.filter(organization_id=organization_id, id__in=petty_ids).order_by("id"))),
                (ExpenseCategory, self._rows(ExpenseCategory, ExpenseCategory.all_objects.filter(organization_id=organization_id, id__in=expense_ids).order_by("id"))),
                (FiscalYear, self._rows(FiscalYear, FiscalYear.all_objects.filter(organization_id=organization_id, id__in=fiscal_ids).order_by("id"))),
                (WarrantyPlan, self._rows(WarrantyPlan, WarrantyPlan.all_objects.filter(organization_id=organization_id, id__in=warranty_plan_ids).order_by("id"))),
                # Historical payment rows can reference the platform gateway
                # (organization=NULL) as well as a workshop-owned gateway.
                # Copy/reuse every referenced setting so the audit trail keeps
                # a valid protected FK in schemas that predate gateway seeding.
                (PaymentGatewaySetting, self._rows(PaymentGatewaySetting, PaymentGatewaySetting.all_objects.filter(id__in=gateway_ids).order_by("id"))),
                (Device, device_rows),
                (Repair, repair_rows),
                (Invoice, invoice_rows),
                (CustomerRepairRequest, self._rows(CustomerRepairRequest, CustomerRepairRequest.all_objects.filter(organization_id=organization_id, repair_id__in=repair_ids).order_by("id"))),
                (RepairIssueCost, issue_rows),
                (RepairAccessory, self._rows(RepairAccessory, RepairAccessory.all_objects.filter(organization_id=organization_id, repair_id__in=repair_ids).order_by("id"))),
                (RepairAttachment, self._rows(RepairAttachment, RepairAttachment.all_objects.filter(organization_id=organization_id, repair_id__in=repair_ids).order_by("id"))),
                (RepairFeedback, self._rows(RepairFeedback, RepairFeedback.all_objects.filter(organization_id=organization_id, repair_id__in=repair_ids).order_by("id"))),
                (AIRepairGuidance, self._rows(AIRepairGuidance, AIRepairGuidance.all_objects.filter(organization_id=organization_id, repair_id__in=repair_ids).order_by("id"))),
                (RepairNotification, self._rows(RepairNotification, RepairNotification.all_objects.filter(organization_id=organization_id, repair_id__in=repair_ids).order_by("id"))),
                (RepairWarranty, warranty_rows),
                (WarrantyClaim, self._rows(WarrantyClaim, WarrantyClaim.all_objects.filter(organization_id=organization_id, warranty_id__in=warranty_ids).order_by("id"))),
                (WarrantyRenewal, self._rows(WarrantyRenewal, WarrantyRenewal.all_objects.filter(organization_id=organization_id, warranty_id__in=warranty_ids).order_by("id"))),
                (PaymentTransaction, payment_rows),
                (InventoryMovement, self._rows(InventoryMovement, InventoryMovement.all_objects.filter(organization_id=organization_id, repair_id__in=repair_ids).order_by("id"))),
                (FinancialTransaction, transaction_rows),
            ])
        return selections

    @staticmethod
    def _usable(value):
        return value is not None and value != ""

    @staticmethod
    def _manager(model):
        return getattr(model, "all_objects", model._default_manager)

    def _unique_lookups(self, model, values):
        candidates = []
        for field in model._meta.concrete_fields:
            if field.primary_key:
                continue
            if field.unique and self._usable(values.get(field.attname)):
                candidates.append({field.attname: values[field.attname]})
        for constraint in model._meta.constraints:
            if not isinstance(constraint, models.UniqueConstraint) or not constraint.fields:
                continue
            lookup = {}
            valid = True
            for name in constraint.fields:
                field = model._meta.get_field(name)
                value = values.get(field.attname)
                if not self._usable(value):
                    valid = False
                    break
                lookup[field.attname] = value
            if valid:
                candidates.append(lookup)
        return candidates

    @staticmethod
    def _fingerprint(row):
        payload = json.dumps(row, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def _mapped_values(self, model, row, id_maps, selected_source_ids):
        values = {key: value for key, value in row.items() if key != model._meta.pk.attname}
        for field in model._meta.concrete_fields:
            if not field.is_relation or not getattr(field, "remote_field", None):
                continue
            related = field.remote_field.model
            old_value = values.get(field.attname)
            if old_value is None or related not in selected_source_ids:
                continue
            mapped = id_maps.get(related, {}).get(old_value)
            if mapped is None:
                # Seeded/global reference rows (for example the default
                # warranty plan) are not selected for organization recovery.
                # Keeping their PK is safe only when that source PK was not in
                # the selected set and the target schema actually owns it.
                if old_value not in selected_source_ids[related] and self._manager(related).filter(pk=old_value).exists():
                    continue
                raise CommandError(
                    f"Unresolved dependency {model._meta.label}.{field.name} -> "
                    f"{related._meta.label}#{old_value}"
                )
            values[field.attname] = mapped
        return values

    def _insert_row(self, model, values, target_schema):
        fields = [
            field for field in model._meta.concrete_fields
            if not field.primary_key and field.attname in values
        ]
        columns = ", ".join(connection.ops.quote_name(field.column) for field in fields)
        placeholders = ", ".join(["%s"] * len(fields))
        table = f'{connection.ops.quote_name(target_schema)}.{connection.ops.quote_name(model._meta.db_table)}'
        pk_column = connection.ops.quote_name(model._meta.pk.column)
        with connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO {table} ({columns}) VALUES ({placeholders}) RETURNING {pk_column}",
                [
                    field.get_db_prep_save(values[field.attname], connection=connection)
                    for field in fields
                ],
            )
            return cursor.fetchone()[0]

    @staticmethod
    def _sync_sequence(model, target_schema):
        table = f'{connection.ops.quote_name(target_schema)}.{connection.ops.quote_name(model._meta.db_table)}'
        pk_column = connection.ops.quote_name(model._meta.pk.column)
        relation_name = f'{target_schema}.{model._meta.db_table}'
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_get_serial_sequence(%s, %s)", [relation_name, model._meta.pk.column])
            sequence_name = cursor.fetchone()[0]
            if not sequence_name:
                return
            cursor.execute(f"SELECT COALESCE(MAX({pk_column}), 0) FROM {table}")
            maximum = int(cursor.fetchone()[0] or 0)
            cursor.execute("SELECT setval(%s, %s, %s)", [sequence_name, max(maximum, 1), maximum > 0])

    def _copy(self, organization, source_schema, target_schema, selections):
        selected_source_ids = {
            model: {row[model._meta.pk.attname] for row in rows}
            for model, rows in selections.items()
        }
        id_maps = {model: {} for model in selections}
        report = OrderedDict()
        with tenant_schema_context(target_schema):
            # A source repair can already exist in the dedicated schema because
            # it was part of the Legacy import.  Reuse its complete identity
            # chain before customer/device cloning, otherwise a harmless PK
            # collision could leave orphan duplicate devices behind.
            source_devices = {row["id"]: row for row in selections.get(Device, [])}
            source_customers = {row["id"]: row for row in selections.get(Customer, [])}
            for repair_row in selections.get(Repair, []):
                code = repair_row.get("code")
                if not code:
                    continue
                target_repair = (
                    Repair.all_objects.select_related("device")
                    .filter(code=code, organization_id=organization.pk)
                    .first()
                )
                if not target_repair:
                    continue
                source_repair_id = repair_row["id"]
                source_device_id = repair_row.get("device_id")
                id_maps[Repair][source_repair_id] = target_repair.pk
                if source_device_id and source_device_id in source_devices:
                    id_maps[Device][source_device_id] = target_repair.device_id
                    source_customer_id = source_devices[source_device_id].get("customer_id")
                    if source_customer_id and source_customer_id in source_customers:
                        id_maps[Customer][source_customer_id] = target_repair.device.customer_id

            for model, rows in selections.items():
                entity_type = model._meta.label_lower[:40]
                if rows:
                    # Legacy imports may preserve explicit primary keys without
                    # advancing PostgreSQL sequences. Align before allocating a
                    # collision-free recovery identifier.
                    self._sync_sequence(model, target_schema)
                existing_maps = {
                    item.legacy_key: item
                    for item in LegacyImportMapping.objects.filter(
                        organization_id=organization.pk,
                        source_system=SOURCE_SYSTEM,
                        entity_type=entity_type,
                    )
                }
                created = reused = mapped = 0
                for row in rows:
                    source_pk = row[model._meta.pk.attname]
                    legacy_key = f"{source_schema}:{source_pk}"
                    if source_pk in id_maps[model]:
                        target_pk = id_maps[model][source_pk]
                        LegacyImportMapping.objects.update_or_create(
                            organization_id=organization.pk,
                            source_system=SOURCE_SYSTEM,
                            entity_type=entity_type,
                            legacy_key=legacy_key,
                            defaults={
                                "target_app": model._meta.app_label,
                                "target_model": model._meta.model_name,
                                "target_pk": str(target_pk),
                                "source_fingerprint": self._fingerprint(row),
                                "metadata": {
                                    "source_schema": source_schema,
                                    "target_schema": target_schema,
                                    "reused_by_repair_code": True,
                                },
                            },
                        )
                        reused += 1
                        continue
                    mapping = existing_maps.get(legacy_key)
                    if mapping and self._manager(model).filter(pk=mapping.target_pk).exists():
                        id_maps[model][source_pk] = int(mapping.target_pk)
                        mapped += 1
                        continue

                    values = self._mapped_values(model, row, id_maps, selected_source_ids)
                    target = None
                    for lookup in self._unique_lookups(model, values):
                        target = self._manager(model).filter(**lookup).order_by("pk").first()
                        if target:
                            break
                    if target:
                        target_pk = target.pk
                        reused += 1
                    else:
                        target_pk = self._insert_row(model, values, target_schema)
                        created += 1
                    id_maps[model][source_pk] = target_pk
                    LegacyImportMapping.objects.update_or_create(
                        organization_id=organization.pk,
                        source_system=SOURCE_SYSTEM,
                        entity_type=entity_type,
                        legacy_key=legacy_key,
                        defaults={
                            "target_app": model._meta.app_label,
                            "target_model": model._meta.model_name,
                            "target_pk": str(target_pk),
                            "source_fingerprint": self._fingerprint(row),
                            "metadata": {
                                "source_schema": source_schema,
                                "target_schema": target_schema,
                            },
                        },
                    )
                if rows:
                    report[model._meta.label] = {
                        "source": len(rows),
                        "created": created,
                        "reused": reused,
                        "already_mapped": mapped,
                    }
                    if created:
                        self._sync_sequence(model, target_schema)
        return report

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError("This recovery command requires PostgreSQL.")
        source_schema = (options["source_schema"] or "").strip()
        since_days = max(1, min(int(options["since_days"] or 6), 30))
        if not self._schema_exists(source_schema):
            raise CommandError(f"Source schema {source_schema!r} does not exist.")
        with public_schema_context():
            organizations = list(
                Organization.objects.filter(pk__in=set(options["organization_id"])).order_by("id")
            )
        if len(organizations) != len(set(options["organization_id"])):
            raise CommandError("One or more organization IDs do not exist.")

        cutoff = timezone.now() - timedelta(days=since_days)
        output = {
            "mode": "commit" if options["commit"] else "dry-run",
            "source_schema": source_schema,
            "cutoff": cutoff.isoformat(),
            "organizations": [],
        }
        with transaction.atomic():
            for organization in organizations:
                target_schema = organization.schema_name
                if not target_schema or target_schema == source_schema or not self._schema_exists(target_schema):
                    raise CommandError(f"Invalid target schema for organization #{organization.pk}.")
                selections = self._collect(organization.pk, source_schema, cutoff)
                report = self._copy(organization, source_schema, target_schema, selections)
                output["organizations"].append({
                    "organization_id": organization.pk,
                    "organization": organization.name,
                    "target_schema": target_schema,
                    "models": report,
                })
            if not options["commit"]:
                transaction.set_rollback(True)

        self.stdout.write(json.dumps(output, ensure_ascii=False, indent=2, default=str))
        if options["commit"]:
            self.stdout.write(self.style.SUCCESS("Split tenant data recovery committed."))
        else:
            self.stdout.write(self.style.WARNING("DRY-RUN completed and rolled back; no business rows were persisted."))
