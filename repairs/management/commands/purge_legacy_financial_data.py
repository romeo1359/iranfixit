from __future__ import annotations

import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from billing.models import FinancialTransaction, Invoice, PaymentTransaction
from billing.services.balances import rebuild_all_balances
from repairs.legacy_import_models import LegacyImportMapping, LegacyImportRun
from repairs.models import Repair, RepairIssueCost
from saas.models import Organization
from saas.services import public_schema_context, tenant_schema_context


ZERO = Decimal("0")


class Command(BaseCommand):
    help = (
        "Remove only finance fields created by a traced Legacy import while "
        "preserving organizations, people, devices, repairs, faults and accessories."
    )

    def add_arguments(self, parser):
        parser.add_argument("--commit", action="store_true", help="Apply the purge; default is dry-run.")
        parser.add_argument("--source-system", default="iranfix_legacy")
        parser.add_argument(
            "--organization-id",
            action="append",
            type=int,
            dest="organization_ids",
            help="Limit to one or more organizations. May be repeated.",
        )
        parser.add_argument("--report", help="Write the JSON report inside the project directory.")
        parser.add_argument(
            "--backup",
            help="Required with --commit. Write a reversible JSONL backup inside the project directory.",
        )

    def handle(self, *args, **options):
        source_system = options["source_system"].strip()
        selected_ids = set(options.get("organization_ids") or [])
        plans = self._build_plans(source_system, selected_ids)
        protected = sum(item["protected_payment_transactions"] for item in plans)
        if protected:
            raise CommandError(
                f"Purge blocked: {protected} gateway payment transaction(s) reference Legacy invoices."
            )
        if options["commit"] and not options.get("backup"):
            raise CommandError("--commit requires --backup so the targeted Legacy finance fields remain recoverable.")

        report = {
            "mode": "commit" if options["commit"] else "dry-run",
            "source_system": source_system,
            "organizations_selected": sorted(selected_ids),
            "schemas": [self._public_plan(item) for item in plans],
            "totals": dict(self._totals(plans)),
            "safety": {
                "only_legacy_mapped_rows": True,
                "people_devices_repairs_faults_preserved": True,
                "gateway_payments_protected": protected,
                "financial_transactions_deleted": 0,
            },
        }

        if options["commit"]:
            backup_path = self._validated_output_path(options["backup"])
            self._write_backup(plans, source_system, backup_path)
            report["backup"] = str(backup_path)
            for item in plans:
                self._apply_plan(item, source_system)
            report["verification"] = self._verify(source_system, selected_ids)
            if any(report["verification"].values()):
                raise CommandError(f"Post-purge verification failed: {report['verification']}")

        self._write_report(report, options.get("report"))
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        if not options["commit"]:
            self.stdout.write(self.style.WARNING("DRY-RUN only; rerun with --commit after reviewing the report."))
        else:
            self.stdout.write(self.style.SUCCESS("Legacy financial payload was removed and operational history was preserved."))

    @staticmethod
    def _candidate_schemas():
        if connection.vendor == "postgresql":
            # Ask PostgreSQL which schemas actually contain the Legacy audit
            # table. This avoids hundreds of expensive per-schema
            # introspection calls on large multi-tenant installations.
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT DISTINCT n.nspname "
                    "FROM pg_catalog.pg_namespace n "
                    "JOIN pg_catalog.pg_class c ON c.relnamespace=n.oid "
                    "WHERE c.relname=%s AND c.relkind IN ('r','p') "
                    "ORDER BY n.nspname",
                    [LegacyImportMapping._meta.db_table],
                )
                return [row[0] for row in cursor.fetchall()]
        with public_schema_context():
            return list(
                Organization.objects.exclude(schema_name="")
                .values_list("schema_name", flat=True)
                .distinct()
                .order_by("schema_name")
            )

    def _build_plans(self, source_system, selected_ids):
        plans = []
        for schema_name in self._candidate_schemas():
            try:
                with tenant_schema_context(schema_name):
                    mappings = LegacyImportMapping.objects.filter(source_system=source_system)
                    if selected_ids:
                        mappings = mappings.filter(organization_id__in=selected_ids)
                    invoice_ids = self._mapped_ids(mappings, "invoice", Invoice)
                    repair_ids = self._mapped_ids(mappings, "repair", Repair)
                    fault_ids = self._mapped_ids(mappings, "fault", RepairIssueCost)
                    if not (invoice_ids or repair_ids or fault_ids):
                        continue
                    linked_gateway = PaymentTransaction.all_objects.filter(invoice_id__in=invoice_ids).count()
                    linked_ledger = FinancialTransaction.all_objects.filter(invoice_id__in=invoice_ids).count()
                    plans.append(
                        {
                            "schema_name": schema_name,
                            "invoice_ids": invoice_ids,
                            "repair_ids": repair_ids,
                            "fault_ids": fault_ids,
                            "legacy_invoice_mappings": len(invoice_ids),
                            "legacy_repairs_to_zero": Repair.all_objects.filter(pk__in=repair_ids).exclude(
                                estimated_customer_cost=ZERO,
                                estimated_workshop_cost=ZERO,
                            ).count(),
                            "legacy_faults_to_zero": RepairIssueCost.all_objects.filter(pk__in=fault_ids).exclude(
                                part_buy_price=ZERO,
                                part_profit=ZERO,
                                technician_fee=ZERO,
                                shop_profit=ZERO,
                                extra_cost=ZERO,
                                gross_price_snapshot__isnull=True,
                                net_price_snapshot__isnull=True,
                                payment_method="none",
                            ).count(),
                            "protected_payment_transactions": linked_gateway,
                            "linked_financial_transactions": linked_ledger,
                        }
                    )
            except Exception as exc:
                raise CommandError(
                    f"Could not audit Legacy data in schema {schema_name}: {type(exc).__name__}: {exc}"
                ) from exc
        return plans

    @staticmethod
    def _mapped_ids(mappings, entity_type, model):
        values = mappings.filter(
            entity_type=entity_type,
            target_app=model._meta.app_label,
            target_model=model._meta.model_name,
        ).values_list("target_pk", flat=True)
        ids = []
        for value in values.iterator(chunk_size=2000):
            try:
                ids.append(int(value))
            except (TypeError, ValueError):
                continue
        return ids

    @staticmethod
    def _public_plan(item):
        return {key: value for key, value in item.items() if not key.endswith("_ids")}

    @staticmethod
    def _totals(plans):
        totals = Counter()
        for item in plans:
            totals["schemas"] += 1
            for key in (
                "legacy_invoice_mappings",
                "legacy_repairs_to_zero",
                "legacy_faults_to_zero",
                "protected_payment_transactions",
                "linked_financial_transactions",
            ):
                totals[key] += item[key]
        return totals

    def _apply_plan(self, item, source_system):
        with tenant_schema_context(item["schema_name"]), transaction.atomic():
            if PaymentTransaction.all_objects.filter(invoice_id__in=item["invoice_ids"]).exists():
                raise CommandError(
                    f"Purge blocked in {item['schema_name']}: a gateway payment now references a Legacy invoice."
                )
            # Ledger rows are never deleted. If a newer transaction points at a
            # Legacy invoice, detach the historical invoice before removing it.
            affected_organization_ids = set(
                Invoice.all_objects.filter(pk__in=item["invoice_ids"]).exclude(organization_id__isnull=True)
                .values_list("organization_id", flat=True)
            )
            affected_organization_ids.update(
                FinancialTransaction.all_objects.filter(invoice_id__in=item["invoice_ids"]).exclude(organization_id__isnull=True)
                .values_list("organization_id", flat=True)
            )
            FinancialTransaction.all_objects.filter(invoice_id__in=item["invoice_ids"]).update(invoice=None)
            Invoice.all_objects.filter(pk__in=item["invoice_ids"]).delete()
            # Detaching an invoice changes whether party-linked ledger rows are
            # interpreted through the invoice sub-ledger or directly. Bulk
            # update bypasses model hooks, so derived party snapshots must be
            # rebuilt explicitly before the purge commits.
            for organization_id in sorted(affected_organization_ids):
                rebuild_all_balances(organization_id=organization_id, write=True)
            LegacyImportMapping.objects.filter(
                source_system=source_system,
                entity_type="invoice",
                target_pk__in=[str(value) for value in item["invoice_ids"]],
            ).delete()
            Repair.all_objects.filter(pk__in=item["repair_ids"]).update(
                estimated_customer_cost=ZERO,
                estimated_workshop_cost=ZERO,
            )
            RepairIssueCost.all_objects.filter(pk__in=item["fault_ids"]).update(
                part_buy_price=ZERO,
                part_profit=ZERO,
                technician_fee=ZERO,
                shop_profit=ZERO,
                extra_cost=ZERO,
                gross_price_snapshot=None,
                net_price_snapshot=None,
                price_snapshot_at=None,
                payment_method="none",
                seller="",
            )
            for run in LegacyImportRun.objects.filter(source_system=source_system, report__no_finance=True):
                report = dict(run.report or {})
                report["legacy_financial_payload_purged"] = True
                report["legacy_invoices_removed"] = item["legacy_invoice_mappings"]
                run.report = report
                run.save(update_fields=["report"])

    def _verify(self, source_system, selected_ids):
        remaining = Counter()
        for schema_name in self._candidate_schemas():
            try:
                with tenant_schema_context(schema_name):
                    mappings = LegacyImportMapping.objects.filter(source_system=source_system)
                    if selected_ids:
                        mappings = mappings.filter(organization_id__in=selected_ids)
                    invoice_ids = self._mapped_ids(mappings, "invoice", Invoice)
                    repair_ids = self._mapped_ids(mappings, "repair", Repair)
                    fault_ids = self._mapped_ids(mappings, "fault", RepairIssueCost)
                    remaining["legacy_invoice_mappings"] += len(invoice_ids)
                    remaining["legacy_invoices"] += Invoice.all_objects.filter(pk__in=invoice_ids).count()
                    remaining["legacy_repairs_with_amounts"] += Repair.all_objects.filter(pk__in=repair_ids).exclude(
                        estimated_customer_cost=ZERO,
                        estimated_workshop_cost=ZERO,
                    ).count()
                    remaining["legacy_faults_with_amounts"] += RepairIssueCost.all_objects.filter(pk__in=fault_ids).exclude(
                        part_buy_price=ZERO,
                        part_profit=ZERO,
                        technician_fee=ZERO,
                        shop_profit=ZERO,
                        extra_cost=ZERO,
                        gross_price_snapshot__isnull=True,
                        net_price_snapshot__isnull=True,
                        payment_method="none",
                    ).count()
            except Exception as exc:
                raise CommandError(
                    f"Could not verify Legacy purge in schema {schema_name}: {type(exc).__name__}: {exc}"
                ) from exc
        return dict(remaining)

    @staticmethod
    def _write_report(report, explicit):
        if not explicit:
            return
        output = Command._validated_output_path(explicit)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    @staticmethod
    def _validated_output_path(explicit):
        output = Path(explicit).expanduser().resolve()
        base = Path(settings.BASE_DIR).resolve()
        if output != base and base not in output.parents:
            raise CommandError("Output path must be inside the project workspace.")
        return output

    def _write_backup(self, plans, source_system, output):
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_suffix(output.suffix + ".tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps({
                "record_type": "header",
                "format": "iranfixit-legacy-finance-purge-v1",
                "source_system": source_system,
            }, ensure_ascii=False) + "\n")
            for item in plans:
                with tenant_schema_context(item["schema_name"]):
                    for row in Invoice.all_objects.filter(pk__in=item["invoice_ids"]).values(
                        "id", "organization_id", "repair_id", "total_cost", "discount_amount",
                        "deposit_amount", "paid_amount", "credit_amount", "is_paid", "paid_at",
                    ).iterator(chunk_size=1000):
                        handle.write(json.dumps({
                            "record_type": "invoice",
                            "schema_name": item["schema_name"],
                            "data": row,
                        }, ensure_ascii=False, default=str) + "\n")
                    for row in Repair.all_objects.filter(pk__in=item["repair_ids"]).values(
                        "id", "organization_id", "estimated_customer_cost", "estimated_workshop_cost",
                    ).iterator(chunk_size=1000):
                        handle.write(json.dumps({
                            "record_type": "repair_estimate",
                            "schema_name": item["schema_name"],
                            "data": row,
                        }, ensure_ascii=False, default=str) + "\n")
                    for row in RepairIssueCost.all_objects.filter(pk__in=item["fault_ids"]).values(
                        "id", "organization_id", "part_buy_price", "part_profit", "technician_fee",
                        "shop_profit", "extra_cost", "gross_price_snapshot", "net_price_snapshot",
                        "price_snapshot_at", "payment_method", "seller",
                    ).iterator(chunk_size=1000):
                        handle.write(json.dumps({
                            "record_type": "repair_fault_finance",
                            "schema_name": item["schema_name"],
                            "data": row,
                        }, ensure_ascii=False, default=str) + "\n")
                    for row in LegacyImportMapping.objects.filter(
                        source_system=source_system,
                        entity_type="invoice",
                        target_pk__in=[str(value) for value in item["invoice_ids"]],
                    ).values().iterator(chunk_size=1000):
                        handle.write(json.dumps({
                            "record_type": "invoice_mapping",
                            "schema_name": item["schema_name"],
                            "data": row,
                        }, ensure_ascii=False, default=str) + "\n")
        temporary.replace(output)
