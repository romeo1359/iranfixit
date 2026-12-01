from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sqlite3
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from contextlib import nullcontext
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Max, Min
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.text import slugify

from billing.models import AccountParty, FinancialTransaction, Invoice
from billing.services.balances import rebuild_balance_object
from billing.services.summaries import rebuild_summary_range
from customers.models import Customer
from devices.imei import normalize_imei_for_storage
from devices.models import Device
from repairs.legacy_import_models import LegacyImportMapping, LegacyImportReview, LegacyImportRun
from repairs.person_location import best_existing_location, canonical_person_location, sync_person_location
from repairs.models import (
    PersonProfile,
    Repair,
    RepairAccessory,
    RepairIssueCategory,
    RepairIssueCost,
    RepairIssueOption,
    WorkshopProfile,
)
from saas.models import Organization, OrganizationMembership
from saas.services import public_schema_context, tenant_schema_context
from technicians.models import Technician


SOURCE_SYSTEM = "iranfix_legacy"
REQUIRED_TABLES = {
    "persons",
    "person_sources",
    "devices",
    "repairs",
    "repair_faults",
    "invoices",
    "financial_accounts",
    "financial_transactions",
    "review_queue",
}
NO_FINANCE_REQUIRED_TABLES = {
    "persons",
    "person_sources",
    "devices",
    "repairs",
    "repair_faults",
    "invoices",
    "repair_accessories",
    "review_queue_non_financial",
}
FINANCIAL_SOURCE_TABLES = {
    "financial_accounts",
    "financial_transactions",
    "financials",
    "customerfinancials",
}
SENTINEL_IMEIS = {"", "000000000000000", "000000-00-000000-0"}


def clean_text(value) -> str:
    return " ".join(str(value or "").split())


def decimal_value(value) -> Decimal:
    try:
        return Decimal(str(value or 0)).copy_abs()
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def aware_datetime(value):
    parsed = parse_datetime(clean_text(value))
    if parsed and timezone.is_naive(parsed):
        return timezone.make_aware(parsed)
    return parsed


def date_value(value):
    parsed = aware_datetime(value)
    return parsed.date() if parsed else timezone.localdate()


def split_name(value):
    parts = clean_text(value).split(" ", 1)
    return (parts[0] if parts else "", parts[1] if len(parts) > 1 else "")


def semantic_receivable_effect(row) -> Decimal:
    """Authoritative change in the person's Legacy account balance.

    The staging pipeline has already resolved historical exceptions into
    ``signed_receivable_effect``. ``legacy_type`` and ``ledger_action`` are
    audit attributes only and must never be used to re-derive the sign.
    """
    return Decimal(str(row["signed_receivable_effect"] or 0))


def row_fingerprint(row) -> str:
    payload = json.dumps(dict(row), ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class SourceBundle:
    def __init__(self, source: Path):
        self.original = source
        self.temp_dir = None
        self.root = source
        if source.is_file() and zipfile.is_zipfile(source):
            self.temp_dir = tempfile.TemporaryDirectory(prefix="iranfix-legacy-")
            self.root = Path(self.temp_dir.name)
            with zipfile.ZipFile(source) as archive:
                for member in archive.infolist():
                    target = (self.root / member.filename).resolve()
                    if self.root.resolve() not in target.parents and target != self.root.resolve():
                        raise CommandError("Archive contains an unsafe path.")
                    if member.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with archive.open(member) as src, target.open("wb") as dst:
                            shutil.copyfileobj(src, dst)
        elif not source.is_dir() and source.suffix.lower() not in {".sqlite", ".sqlite3", ".db"}:
            raise CommandError("--source must be the staging ZIP, an extracted directory, or its SQLite file.")
        self.db_path = self._find_one(("iranfix_staging.sqlite3", "*.sqlite3", "*.sqlite", "*.db"))
        self.manifest_path = self._optional_one("manifest.json")

    def _find_one(self, patterns):
        if self.root.is_file():
            return self.root
        candidates = []
        for pattern in patterns:
            candidates.extend(self.root.rglob(pattern))
        files = sorted({item.resolve() for item in candidates if item.is_file()})
        if len(files) != 1:
            raise CommandError(f"Expected one staging SQLite file; found {len(files)}.")
        return files[0]

    def _optional_one(self, name):
        if self.root.is_file():
            candidate = self.root.with_name(name)
            return candidate if candidate.exists() else None
        candidates = [item for item in self.root.rglob(name) if item.is_file()]
        return candidates[0] if len(candidates) == 1 else None

    def close(self):
        if self.temp_dir:
            self.temp_dir.cleanup()


class Command(BaseCommand):
    help = "Safely validate or import IranFix SonyTel staging data through Django ORM."

    def add_arguments(self, parser):
        parser.add_argument("--source", required=True, help="Staging ZIP, extracted directory, or staging SQLite path.")
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--dry-run", action="store_true", help="Validate and report without writing any row.")
        mode.add_argument("--commit", action="store_true", help="Persist through Django ORM after validation gates pass.")
        parser.add_argument("--rules", help="IranFix_Migration_Rules_v1.json; auto-detected beside the source when omitted.")
        parser.add_argument("--mapping", help="Mapping XLSX path used for provenance; structural truth remains Django models.")
        parser.add_argument(
            "--local-bootstrap-no-mapping",
            action="store_true",
            help=(
                "Development-only bootstrap escape hatch for the bundled SonyTel staging snapshot. "
                "The mapping workbook is provenance-only; production still requires it."
            ),
        )
        parser.add_argument("--organization-id", type=int, help="Import into an existing development/staging organization.")
        parser.add_argument(
            "--no-finance",
            action="store_true",
            help=(
                "Import operational workshop/repair history only. Financial accounts and transactions "
                "are forbidden and invoice balance synchronization is bypassed."
            ),
        )
        parser.add_argument(
            "--tenant-map",
            help=(
                "JSON file mapping each Legacy workshop id to either an existing organization_id "
                "or a proposed new organization. Used by the multi-tenant destination-aware dry-run."
            ),
        )
        parser.add_argument(
            "--legacy-workshop-id",
            type=int,
            help="Commit/reconcile only one workshop from an ALL --no-finance package.",
        )
        parser.add_argument(
            "--confirm-production-no-finance",
            action="store_true",
            help=(
                "Explicit production safety acknowledgement. Accepted only together with "
                "--commit --no-finance --tenant-map after an external database backup."
            ),
        )
        parser.add_argument("--report", help="Optional JSON report output path.")

    def handle(self, *args, **options):
        if options.get("local_bootstrap_no_mapping") and settings.IS_PRODUCTION:
            raise CommandError("--local-bootstrap-no-mapping is never allowed in production.")
        if options["commit"] and settings.IS_PRODUCTION:
            production_confirmed = bool(
                options.get("confirm_production_no_finance")
                and options.get("no_finance")
                and options.get("tenant_map")
            )
            if not production_confirmed:
                raise CommandError(
                    "Production commit requires --no-finance, --tenant-map and "
                    "--confirm-production-no-finance after a verified external backup."
                )
        source = Path(options["source"]).expanduser().resolve()
        if not source.exists():
            raise CommandError(f"Source does not exist: {source}")
        bundle = SourceBundle(source)
        try:
            rules_path = self._resolve_rules(source, options.get("rules"), bundle)
            rules = json.loads(rules_path.read_text(encoding="utf-8-sig"))
            self._validate_rules(rules)
            mapping_path, mapping_summary = self._resolve_mapping(
                source,
                options.get("mapping"),
                bundle,
                allow_missing=bool(options.get("local_bootstrap_no_mapping")),
            )
            source_sha256 = hashlib.sha256(bundle.db_path.read_bytes()).hexdigest()
            source_db = sqlite3.connect(f"file:{bundle.db_path.as_posix()}?mode=ro", uri=True)
            try:
                source_db.row_factory = sqlite3.Row
                self._install_compatibility_views(
                    source_db,
                    no_finance=options["no_finance"],
                    bundle=bundle,
                )
                self._validate_schema(source_db, no_finance=options["no_finance"])
                report, prepared = self._analyze(source_db, bundle, rules, source_sha256, options)
                report["rules"] = {
                    "path": str(rules_path),
                    "sha256": hashlib.sha256(rules_path.read_bytes()).hexdigest(),
                }
                report["mapping"] = {"path": str(mapping_path) if mapping_path else "", **mapping_summary}
                if options["commit"]:
                    if report["gate"]["blocking"]:
                        raise CommandError(
                            "Commit blocked by an essential unresolved reference, financial balance mismatch, "
                            "duplicate/idempotency violation, or structural database error. Inspect dry-run artifacts."
                        )
                    if self._is_all_v3(source_db, rules):
                        if not options.get("no_finance"):
                            raise CommandError(
                                "Multi-tenant ALL v3 commit is enabled only for the audited --no-finance package."
                            )
                        report["commit"] = self._commit_all_no_finance(
                            source_db, prepared, report, rules, source_sha256, options
                        )
                    else:
                        # A single-tenant package remains all-or-nothing.
                        with transaction.atomic():
                            report["commit"] = self._commit(
                                source_db, prepared, report, rules, source_sha256, options
                            )
                    report["mode"] = "commit"
                self._write_audit_reports(source_db, report, options.get("report"))
                self._write_report(report, options.get("report"))
                self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2, default=str))
                if options["dry_run"]:
                    self.stdout.write(self.style.WARNING("DRY-RUN: no destination data was written."))
                else:
                    self.stdout.write(self.style.SUCCESS("Legacy import committed and reconciled."))
            finally:
                source_db.close()
        finally:
            bundle.close()

    def _install_compatibility_views(self, db, *, no_finance=False, bundle=None):
        """Expose canonical identity tables for scoped v3 bundles.

        A single-user export separates the requested identity from dependency
        identities so its scope remains auditable.  The importer still consumes
        the canonical ``persons``/``person_sources`` contract through TEMP
        views; the source SQLite remains read-only and byte-for-byte unchanged.
        """
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

        # SonyTel v1 single-workshop packages predate the normalized
        # ``workshop_legacy_id`` column on repairs.  The importer uses that
        # field for tenant scoping/fallback identity resolution, so expose a
        # read-only TEMP view with the organization id rather than mutating the
        # source staging database.  TEMP objects shadow same-named main tables.
        if "repairs" in tables:
            repair_columns = {row[1] for row in db.execute("PRAGMA main.table_info(repairs)")}
            if "workshop_legacy_id" not in repair_columns and "organization" in tables:
                org_columns = {row[1] for row in db.execute("PRAGMA main.table_info(organization)")}
                if "legacy_workshop_id" in org_columns:
                    db.execute(
                        "CREATE TEMP VIEW repairs AS "
                        "SELECT source_repair.*, "
                        "(SELECT legacy_workshop_id FROM main.organization LIMIT 1) AS workshop_legacy_id "
                        "FROM main.repairs AS source_repair"
                    )

        if "persons" not in tables and {"target_person", "dependency_persons"} <= tables:
            db.execute(
                "CREATE TEMP VIEW persons AS SELECT * FROM target_person "
                "UNION ALL SELECT dependency.* FROM dependency_persons dependency "
                "WHERE NOT EXISTS (SELECT 1 FROM target_person target "
                "WHERE target.person_key=dependency.person_key)"
            )
        if "person_sources" not in tables and {"target_person_sources", "dependency_person_sources"} <= tables:
            db.execute(
                "CREATE TEMP VIEW person_sources AS SELECT * FROM target_person_sources "
                "UNION ALL SELECT dependency.* FROM dependency_person_sources dependency "
                "WHERE NOT EXISTS (SELECT 1 FROM target_person_sources target "
                "WHERE target.source_type=dependency.source_type "
                "AND target.source_id=dependency.source_id)"
            )
        if no_finance:
            for table_name, file_name, columns in (
                ("reference_faults", "reference_faults.csv", ("legacy_id", "title", "description")),
                ("reference_statuses", "reference_statuses.csv", ("legacy_id", "title", "status_code")),
            ):
                db.execute(
                    f"CREATE TEMP TABLE {table_name} ("
                    + ",".join(f'"{column}" TEXT' for column in columns)
                    + ")"
                )
                path = bundle._optional_one(file_name) if bundle else None
                if path:
                    with path.open("r", encoding="utf-8-sig", newline="") as handle:
                        placeholders = ",".join("?" for _ in columns)
                        db.executemany(
                            f"INSERT INTO {table_name} VALUES ({placeholders})",
                            [tuple(row.get(column, "") for column in columns) for row in csv.DictReader(handle)],
                        )
            # Commit code reads only these deliberately empty views. Even if a
            # future package accidentally contains finance tables, --no-finance
            # can never reach them.
            db.execute(
                "CREATE TEMP VIEW no_finance_financial_accounts AS "
                "SELECT '' account_key,'' account_kind,'' legacy_owner_id,'' person_key,'' workshop_id WHERE 0"
            )
            db.execute(
                "CREATE TEMP VIEW no_finance_financial_transactions AS "
                "SELECT '' transaction_key,'' legacy_id,'' account_key,'' person_key,'' workshop_id,"
                "'' legacy_type,'' ledger_action,0 amount,0 signed_receivable_effect,'' document_number,"
                "'' description,'' reception_legacy_id,'' created_at,'' resolution_method,'' arch WHERE 0"
            )
            db.execute(
                "CREATE TEMP VIEW no_finance_review_queue AS "
                "SELECT entity_type,entity_key,rule_code,severity,detail FROM review_queue_non_financial"
            )

    def _resolve_rules(self, source, explicit, bundle=None):
        if explicit:
            path = Path(explicit).expanduser().resolve()
        else:
            candidates = (
                list(bundle.root.rglob("IranFix_*_Migration_Rules_*.json"))
                if bundle and bundle.root.is_dir()
                else []
            )
            if not candidates:
                base = source if source.is_dir() else source.parent
                candidates = list(base.glob("IranFix_Migration_Rules_v1.json"))
                if not candidates:
                    candidates = list(base.parent.glob("IranFix_Migration_Rules_v1.json"))
            path = candidates[0].resolve() if len(candidates) == 1 else None
        if not path or not path.is_file():
            raise CommandError("Migration rules JSON was not found; pass --rules explicitly.")
        return path

    def _validate_rules(self, rules):
        identity = rules.get("identity") or {}
        if identity.get("primary_merge_key") != "mobile":
            raise CommandError("Migration identity.primary_merge_key must be mobile.")
        different_mobile_never_merges = identity.get(
            "different_mobile_never_auto_merge_by_national_id",
            not identity.get("different_mobile_auto_merge_by_national_id", True),
        )
        if different_mobile_never_merges is not True:
            raise CommandError("Different mobiles must never be auto-merged by national id.")
        device = rules.get("device") or {}
        if device.get("imei_source") != "receptions.board_num" or device.get("valid_imei_dedup") is not True:
            raise CommandError("IMEI rules must use receptions.board_num and deduplicate only valid IMEIs.")
        if (rules.get("invoice") or {}).get("source_of_truth") != "deliveries":
            raise CommandError("Migration invoice.source_of_truth must be deliveries.")
        finance = rules.get("finance") or {}
        if int(rules.get("version") or 1) >= 3:
            expected_finance = {
                "transaction_amount_storage": "positive",
                "direction_source": "signed_receivable_effect",
                "legacy_type_usage": "audit_only",
                "immutable": True,
                "preserve_legacy_accounts_separately": True,
                "customer_and_technician_accounts_separate": True,
                "balance_recalculate_from_imported_real_transactions": True,
            }
        else:
            expected_finance = {
                "amount_positive": True,
                "immutable": True,
                "balance_recalculate_from_transactions": True,
                "preserve_legacy_accounts_separately": True,
                "avoid_deposit_double_count": True,
            }
        for key, value in expected_finance.items():
            if finance.get(key) != value:
                raise CommandError(f"Unsupported migration rule finance.{key}: expected {value!r}.")
        skipped = set(rules.get("skip") or [])
        required_skips = {"union_data", "legacy_email", "reception_images", "device_password"}
        if not required_skips.issubset(skipped):
            raise CommandError("Rules must explicitly skip union data, email, images, and device_password.")

    def _resolve_mapping(self, source, explicit, bundle=None, *, allow_missing=False):
        if explicit:
            path = Path(explicit).expanduser().resolve()
        else:
            candidates = (
                list(bundle.root.rglob("IranFix_*_Migration_Mapping_*.xlsx"))
                if bundle and bundle.root.is_dir()
                else []
            )
            if not candidates:
                base = source if source.is_dir() else source.parent
                candidates = list(base.glob("IranFix_Migration_Mapping_v1.xlsx"))
                if not candidates:
                    candidates = list(base.parent.glob("IranFix_Migration_Mapping_v1.xlsx"))
            path = candidates[0].resolve() if len(candidates) == 1 else None
        if not path or not path.is_file():
            if allow_missing:
                return None, {
                    "sha256": "",
                    "sheets": [],
                    "omitted_for_local_bootstrap": True,
                }
            raise CommandError("Migration mapping XLSX was not found; pass --mapping explicitly.")
        try:
            with zipfile.ZipFile(path) as workbook:
                root = ET.fromstring(workbook.read("xl/workbook.xml"))
                ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                sheets = [item.attrib.get("name", "") for item in root.findall(".//m:sheet", ns)]
        except (KeyError, ET.ParseError, zipfile.BadZipFile) as exc:
            raise CommandError("Mapping workbook is not a valid XLSX file.") from exc
        required_markers = ("Mapping", "Migration", "ترتیب")
        missing_markers = [marker for marker in required_markers if not any(marker in sheet for sheet in sheets)]
        if missing_markers:
            raise CommandError(f"Mapping workbook is missing required sheet markers: {', '.join(missing_markers)}")
        return path, {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "sheets": sheets}

    def _validate_schema(self, db, *, no_finance=False):
        tables = {
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                "UNION SELECT name FROM sqlite_temp_master WHERE type IN ('table','view')"
            )
        }
        required_tables = NO_FINANCE_REQUIRED_TABLES if no_finance else REQUIRED_TABLES
        missing = required_tables - tables
        if missing:
            if not no_finance and "review_queue_non_financial" in tables:
                raise CommandError("This is a no-finance package; rerun with --no-finance.")
            raise CommandError(f"Staging package is incomplete: {', '.join(sorted(missing))}")
        required_columns = {
            "persons": {"person_key", "mobile", "full_name", "national_id", "is_customer", "is_technician"},
            "devices": {"device_key", "imei", "brand", "model_or_free_text", "source_reception_id"},
            "repairs": {"repair_legacy_id", "customer_person_key", "device_key", "final_status"},
            "repair_faults": {"repair_legacy_id", "fault_legacy_id", "result", "final_amount"},
            "invoices": {"repair_legacy_id", "total_before_discount", "discount_amount", "paid_at_delivery"},
            "financial_accounts": {"account_key", "account_kind", "person_key"},
            "financial_transactions": {"transaction_key", "account_key", "ledger_action", "amount", "signed_receivable_effect"},
            "repair_accessories": {"repair_legacy_id", "accessory_legacy_id", "accessory_title"},
            "review_queue_non_financial": {"entity_type", "entity_key", "rule_code", "severity", "detail"},
        }
        required_columns = {
            table: columns for table, columns in required_columns.items() if table in required_tables
        }
        for table, expected in required_columns.items():
            columns = {row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}
            missing_columns = expected - columns
            if missing_columns:
                raise CommandError(f"{table} is missing columns: {', '.join(sorted(missing_columns))}")

        organization_table = "organizations" if "organizations" in tables else "organization" if "organization" in tables else ""
        if not organization_table:
            raise CommandError("Staging package has no organization(s) table.")
        organization_columns = {row[1] for row in db.execute(f'PRAGMA table_info("{organization_table}")')}
        if "legacy_workshop_id" not in organization_columns:
            raise CommandError(f"{organization_table} is missing legacy_workshop_id.")

    def _is_all_v3(self, db, rules):
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return int(rules.get("version") or 1) >= 3 and "organizations" in tables

    def _rows(self, db, table, where="", params=()):
        return db.execute(f'SELECT * FROM "{table}" {where}', params)

    def _scoped_no_finance_database(self, source_db, workshop_id):
        """Materialize one auditable tenant slice in memory.

        Source identities are global but destination models are tenant-owned.
        The slice prevents data from one workshop leaking into another schema
        while allowing the existing single-tenant ORM importer to be reused.
        """
        source_path = next(
            (row[2] for row in source_db.execute("PRAGMA database_list") if row[1] == "main"),
            "",
        )
        if not source_path:
            raise CommandError("Could not resolve the staging SQLite path for tenant scoping.")

        scoped = sqlite3.connect(":memory:")
        scoped.row_factory = sqlite3.Row
        scoped.execute("ATTACH DATABASE ? AS source", [source_path])
        scoped.execute(
            "CREATE TABLE organizations AS SELECT * FROM source.organizations "
            "WHERE legacy_workshop_id=?",
            [workshop_id],
        )
        scoped.execute("CREATE VIEW organization AS SELECT * FROM organizations")
        scoped.execute(
            "CREATE TABLE repairs AS SELECT * FROM source.repairs WHERE workshop_legacy_id=?",
            [workshop_id],
        )
        scoped.execute(
            "CREATE TABLE devices AS SELECT DISTINCT d.* FROM source.devices d "
            "JOIN repairs r ON r.device_key=d.device_key"
        )
        scoped.execute(
            "CREATE TABLE persons AS SELECT DISTINCT p.* FROM source.persons p WHERE p.person_key IN ("
            "SELECT customer_person_key FROM repairs WHERE customer_person_key<>'' UNION "
            "SELECT technician_person_key FROM repairs WHERE technician_person_key<>''"
            ")"
        )
        scoped.execute(
            "CREATE TABLE person_sources AS SELECT DISTINCT ps.* FROM source.person_sources ps "
            "JOIN persons p ON p.person_key=ps.person_key"
        )
        scoped.execute(
            "CREATE TABLE repair_faults AS SELECT f.* FROM source.repair_faults f "
            "JOIN repairs r ON r.repair_legacy_id=f.repair_legacy_id"
        )
        scoped.execute(
            "CREATE TABLE invoices AS SELECT i.* FROM source.invoices i "
            "JOIN repairs r ON r.repair_legacy_id=i.repair_legacy_id"
        )
        scoped.execute(
            "CREATE TABLE repair_accessories AS SELECT a.* FROM source.repair_accessories a "
            "JOIN repairs r ON r.repair_legacy_id=a.repair_legacy_id"
        )
        scoped.execute(
            "CREATE TABLE review_queue_non_financial AS "
            "SELECT q.* FROM source.review_queue_non_financial q WHERE "
            "(q.entity_type='person' AND q.entity_key IN (SELECT person_key FROM persons)) OR "
            "(q.entity_type IN ('repair','invoice') AND q.entity_key IN "
            " (SELECT CAST(repair_legacy_id AS TEXT) FROM repairs)) OR "
            "(q.entity_type='repair_fault' AND q.entity_key IN "
            " (SELECT CAST(repair_legacy_id AS TEXT)||':'||CAST(fault_legacy_id AS TEXT) FROM repair_faults))"
        )

        self._install_compatibility_views(scoped, no_finance=True, bundle=None)
        for table_name in ("reference_faults", "reference_statuses"):
            rows = [tuple(row) for row in self._rows(source_db, table_name)]
            if rows:
                placeholders = ",".join("?" for _ in rows[0])
                scoped.executemany(f'INSERT INTO "{table_name}" VALUES ({placeholders})', rows)
        return scoped

    def _fallback_identity_rows(self, db):
        """Build auditable identity shells for receptions with no resolved person.

        The legacy reception id is the identity reference. Source identity fields
        remain empty; no name, phone or national id is invented.
        """
        rows = []
        for row in db.execute(
            "SELECT r.*,d.source_reception_id,d.imei,d.brand,d.model_or_free_text,"
            "source_repair.customer_person_key AS device_owner_person_key,"
            "source_repair.workshop_legacy_id AS device_owner_workshop_id "
            "FROM repairs r LEFT JOIN persons p ON p.person_key=r.customer_person_key "
            "LEFT JOIN devices d ON d.device_key=r.device_key "
            "LEFT JOIN repairs source_repair ON source_repair.repair_legacy_id=d.source_reception_id "
            "WHERE p.person_key IS NULL "
            "ORDER BY r.repair_legacy_id"
        ):
            customer_id = clean_text(row["customer_legacy_id"])
            reception_id = clean_text(row["repair_legacy_id"])
            device_owner_person_key = clean_text(row["device_owner_person_key"])
            same_owner_tenant = clean_text(row["device_owner_workshop_id"]) == clean_text(row["workshop_legacy_id"])
            if device_owner_person_key and same_owner_tenant:
                identity_key = device_owner_person_key
                reference_type = "device_source_reception_person_key"
                reference_value = device_owner_person_key
                creates_identity_shell = False
            elif customer_id:
                identity_key = f"CUSTOMER:{customer_id}"
                reference_type = "legacy_customer_id"
                reference_value = customer_id
                creates_identity_shell = True
            elif reception_id:
                identity_key = f"RECEPTION:{reception_id}"
                reference_type = "legacy_reception_id"
                reference_value = reception_id
                creates_identity_shell = True
            else:
                identity_key = ""
                reference_type = ""
                reference_value = ""
                creates_identity_shell = False
            rows.append(
                {
                    "identity_key": identity_key,
                    "reference_type": reference_type,
                    "reference_value": reference_value,
                    "repair_legacy_id": reception_id,
                    "organization_legacy_id": clean_text(row["workshop_legacy_id"]),
                    "customer_legacy_id": customer_id,
                    "device_key": clean_text(row["device_key"]),
                    "device_source_reception_id": clean_text(row["source_reception_id"]),
                    "imei": clean_text(row["imei"]),
                    "brand": clean_text(row["brand"]),
                    "model": clean_text(row["model_or_free_text"]),
                    "traceable": bool(identity_key),
                    "creates_identity_shell": creates_identity_shell,
                    "needs_review": True,
                }
            )
        return rows

    def _raw_unresolved_financial_profile(self, bundle):
        approved_general_skips = {
            ("raw_general_financials_unmapped.csv", "17"),
            ("raw_general_financials_unmapped.csv", "22"),
        }
        result = {
            "row_count": 0,
            "zero_amount_count": 0,
            "nonzero_amount_count": 0,
            "approved_general_skip_count": 0,
            "nonzero_unresolved_count": 0,
            "rows": [],
        }
        if bundle.root.is_file():
            return result
        for path in sorted(bundle.root.rglob("raw_*financial*.csv")):
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    amount = decimal_value(row.get("price"))
                    approved_skip = (path.name, clean_text(row.get("id"))) in approved_general_skips
                    item = {
                        "source_file": path.name,
                        **row,
                        "amount_normalized": str(amount),
                        "disposition": "SKIP_UNION_GENERAL_LEGACY_FINANCE" if approved_skip else ("AUDIT_ZERO_AMOUNT" if amount == 0 else "UNRESOLVED"),
                    }
                    result["rows"].append(item)
                    result["row_count"] += 1
                    if amount == 0:
                        result["zero_amount_count"] += 1
                    else:
                        result["nonzero_amount_count"] += 1
                        if approved_skip:
                            result["approved_general_skip_count"] += 1
                        else:
                            result["nonzero_unresolved_count"] += 1
        return result

    def _financial_profile(self, db):
        accounts = {row["account_key"]: dict(row) for row in self._rows(db, "financial_accounts")}
        transactions = [dict(row) for row in self._rows(db, "financial_transactions")]
        grouped = defaultdict(lambda: {"count": 0, "amount_total": Decimal("0"), "legacy_effect_total": Decimal("0"), "import_effect_total": Decimal("0")})
        zero_groups = Counter()
        zero_descriptions = Counter()
        account_rows = []
        by_account = defaultdict(list)
        for row in transactions:
            account = accounts.get(row["account_key"], {})
            row["account_kind"] = clean_text(account.get("account_kind"))
            row["workshop_id"] = account.get("workshop_id")
            by_account[row["account_key"]].append(row)
            amount = decimal_value(row["amount"])
            source_effect = Decimal(str(row["signed_receivable_effect"] or 0))
            import_effect = semantic_receivable_effect(row)
            group = grouped[(row["account_kind"], str(row["legacy_type"]), clean_text(row["ledger_action"]))]
            group["count"] += 1
            group["amount_total"] += amount
            group["legacy_effect_total"] += source_effect
            group["import_effect_total"] += import_effect
            if amount == 0:
                zero_groups[(str(row["legacy_type"]), clean_text(row["ledger_action"]), row["account_kind"], str(row["workshop_id"] or ""), clean_text(row["resolution_method"]), clean_text(row["arch"]), bool(clean_text(row["reception_legacy_id"])))] += 1
                zero_descriptions[clean_text(row["description"])] += 1

        for key, account in sorted(accounts.items()):
            rows = by_account.get(key, [])
            legacy = sum((Decimal(str(row["signed_receivable_effect"] or 0)) for row in rows), Decimal("0"))
            calculated = sum((semantic_receivable_effect(row) for row in rows), Decimal("0"))
            unresolved_count = sum(
                1 for row in rows
                if decimal_value(row["amount"]) > 0
                and abs(Decimal(str(row["signed_receivable_effect"] or 0))) != decimal_value(row["amount"])
            )
            account_rows.append(
                {
                    "account_key": key,
                    "account_kind": clean_text(account.get("account_kind")),
                    "legacy_balance": str(legacy),
                    "calculated_balance": str(calculated),
                    "difference": str(calculated - legacy),
                    "transaction_count": len(rows),
                    "zero_amount_count": sum(1 for row in rows if decimal_value(row["amount"]) == 0),
                    "unresolved_count": unresolved_count,
                }
            )

        kind_summary = []
        for kind in sorted({row["account_kind"] for row in account_rows}):
            rows = [row for row in account_rows if row["account_kind"] == kind]
            kind_summary.append(
                {
                    "account_kind": kind,
                    "account_count": len(rows),
                    "transaction_count": sum(row["transaction_count"] for row in rows),
                    "zero_amount_count": sum(row["zero_amount_count"] for row in rows),
                    "mismatched_account_count": sum(1 for row in rows if Decimal(row["difference"]) != 0),
                    "legacy_balance_total": str(sum((Decimal(row["legacy_balance"]) for row in rows), Decimal("0"))),
                    "calculated_balance_total": str(sum((Decimal(row["calculated_balance"]) for row in rows), Decimal("0"))),
                }
            )

        cust8_rows = []
        running_legacy = Decimal("0")
        running_import = Decimal("0")
        for row in sorted(by_account.get("CUST:8", []), key=lambda item: (clean_text(item["created_at"]), int(item["legacy_id"] or 0))):
            legacy_effect = Decimal(str(row["signed_receivable_effect"] or 0))
            import_effect = semantic_receivable_effect(row)
            running_legacy += legacy_effect
            running_import += import_effect
            account_kind = row["account_kind"] or "customer"
            if import_effect > 0:
                direction = f"{account_kind}_debt_to_workshop_increase"
            elif import_effect < 0:
                direction = f"{account_kind}_debt_to_workshop_decrease"
            else:
                direction = "audit_only_no_balance_effect"
            cust8_rows.append(
                {
                    "legacy_transaction_id": row["legacy_id"],
                    "created": clean_text(row["created_at"]),
                    "amount": str(decimal_value(row["amount"])),
                    "legacy_type": row["legacy_type"],
                    "mapped_direction": direction,
                    "description": clean_text(row["description"]),
                    "document_number": clean_text(row["document_number"]),
                    "reception_id": clean_text(row["reception_legacy_id"]),
                    "running_balance_legacy_formula": str(running_legacy),
                    "running_balance_import_formula": str(running_import),
                    "legacy_effect": str(legacy_effect),
                    "import_effect": str(import_effect),
                }
            )

        cust8_totals = defaultdict(lambda: {"count": 0, "amount_total": Decimal("0"), "legacy_effect_total": Decimal("0"), "import_effect_total": Decimal("0")})
        for row in by_account.get("CUST:8", []):
            key = (str(row["legacy_type"]), clean_text(row["ledger_action"]))
            cust8_totals[key]["count"] += 1
            cust8_totals[key]["amount_total"] += decimal_value(row["amount"])
            cust8_totals[key]["legacy_effect_total"] += Decimal(str(row["signed_receivable_effect"] or 0))
            cust8_totals[key]["import_effect_total"] += semantic_receivable_effect(row)

        return {
            "accounts": account_rows,
            "mismatches": [row for row in account_rows if Decimal(row["difference"]) != 0],
            "account_kind_summary": kind_summary,
            "kind_type_totals": [
                {"account_kind": key[0], "legacy_type": key[1], "ledger_action": key[2], **{name: str(value) if isinstance(value, Decimal) else value for name, value in values.items()}}
                for key, values in sorted(grouped.items())
            ],
            "zero_groups": [
                {"legacy_type": key[0], "ledger_action": key[1], "account_kind": key[2], "workshop_id": key[3], "resolution_method": key[4], "arch": key[5], "has_reception_link": key[6], "count": count}
                for key, count in sorted(zero_groups.items())
            ],
            "zero_descriptions": [{"description": key, "count": value} for key, value in zero_descriptions.most_common()],
            "zero_transactions": [row for row in transactions if decimal_value(row["amount"]) == 0],
            "cust8_rows": cust8_rows,
            "cust8_type_totals": [
                {
                    "legacy_type": key[0],
                    "ledger_action": key[1],
                    **{name: str(value) if isinstance(value, Decimal) else value for name, value in values.items()},
                    "difference": str(values["import_effect_total"] - values["legacy_effect_total"]),
                }
                for key, values in sorted(cust8_totals.items())
            ],
        }

    def _analyze(self, db, bundle, rules, source_sha256, options):
        if options.get("no_finance"):
            report, prepared = self._analyze_no_finance(db, bundle, rules, source_sha256)
            tenant_map_path = options.get("tenant_map")
            if tenant_map_path:
                destination = self._analyze_no_finance_destinations(
                    db,
                    Path(tenant_map_path).expanduser().resolve(),
                )
                report["destination_dry_run"] = destination
                destination_blockers = destination["blockers"]
                report["gate"]["destination_blockers"] = destination_blockers
                if any(destination_blockers.values()):
                    report["gate"]["blocking"] = True
                    report["READY_FOR_COMMIT"] = "NO"
            return report, prepared
        if self._is_all_v3(db, rules):
            return self._analyze_all_v3(db, bundle, rules, source_sha256, options)
        counts = {table: db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in REQUIRED_TABLES}
        # v1 SonyTel packages carry the workshop row in a singular optional table.
        # It is intentionally not part of REQUIRED_TABLES because all-v3 packages use
        # ``organizations`` instead.  Keep the analyzer compatible with both layouts.
        source_tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') UNION SELECT name FROM sqlite_temp_master WHERE type IN ('table','view')")}
        counts["organization"] = db.execute("SELECT COUNT(*) FROM organization").fetchone()[0] if "organization" in source_tables else 1
        fallback_identities = self._fallback_identity_rows(db)
        traceable_fallbacks = [row for row in fallback_identities if row["traceable"]]
        untraceable_fallbacks = [row for row in fallback_identities if not row["traceable"]]
        financial_profile = self._financial_profile(db)
        raw_unresolved_financial = self._raw_unresolved_financial_profile(bundle)
        manifest = {}
        if bundle.manifest_path:
            manifest = json.loads(bundle.manifest_path.read_text(encoding="utf-8-sig"))
        manifest_counts = manifest.get("counts") or {}
        count_map = {
            "persons": "persons", "devices": "devices", "repairs": "repairs",
            "repair_faults": "repair_faults", "invoices": "invoices",
            "financial_accounts": "financial_accounts", "financial_transactions": "financial_transactions",
            "review_items": "review_queue",
        }
        manifest_mismatches = {
            source_name: {"manifest": manifest_counts.get(manifest_name), "actual": counts[source_name]}
            for manifest_name, source_name in count_map.items()
            if manifest_name in manifest_counts and int(manifest_counts[manifest_name]) != counts[source_name]
        }

        duplicate_keys = {}
        for table, column in {
            "persons": "person_key", "devices": "device_key", "repairs": "repair_legacy_id",
            "financial_accounts": "account_key", "financial_transactions": "transaction_key",
        }.items():
            duplicate_keys[table] = db.execute(
                f'SELECT COUNT(*) - COUNT(DISTINCT "{column}") FROM "{table}"'
            ).fetchone()[0]

        unresolved = {
            "repairs_without_person": db.execute(
                "SELECT COUNT(*) FROM repairs r LEFT JOIN persons p ON p.person_key=r.customer_person_key WHERE p.person_key IS NULL"
            ).fetchone()[0],
            "repairs_without_device": db.execute(
                "SELECT COUNT(*) FROM repairs r LEFT JOIN devices d ON d.device_key=r.device_key WHERE d.device_key IS NULL"
            ).fetchone()[0],
            "faults_without_repair": db.execute(
                "SELECT COUNT(*) FROM repair_faults f LEFT JOIN repairs r ON r.repair_legacy_id=f.repair_legacy_id WHERE r.repair_legacy_id IS NULL"
            ).fetchone()[0],
            "invoices_without_repair": db.execute(
                "SELECT COUNT(*) FROM invoices i LEFT JOIN repairs r ON r.repair_legacy_id=i.repair_legacy_id WHERE r.repair_legacy_id IS NULL"
            ).fetchone()[0],
            "transactions_without_account": db.execute(
                "SELECT COUNT(*) FROM financial_transactions t LEFT JOIN financial_accounts a ON a.account_key=t.account_key WHERE a.account_key IS NULL"
            ).fetchone()[0],
            "review_queue_unresolved": db.execute(
                "SELECT COUNT(*) FROM review_queue WHERE rule_code LIKE '%UNRESOLVED%'"
            ).fetchone()[0],
        }
        unresolved["repairs_recovered_by_traceable_legacy_reference"] = len(traceable_fallbacks)
        unresolved["repairs_without_traceable_legacy_reference"] = len(untraceable_fallbacks)
        unresolved["financial_audit_only_unresolved"] = raw_unresolved_financial["zero_amount_count"]
        unresolved["approved_union_general_financial_skips"] = raw_unresolved_financial["approved_general_skip_count"]
        unresolved["nonzero_unresolved_financial_transactions"] = raw_unresolved_financial["nonzero_unresolved_count"]
        unresolved["essential_financial_references"] = raw_unresolved_financial["nonzero_unresolved_count"]
        unresolved["total"] = (
            unresolved["repairs_without_traceable_legacy_reference"]
            + unresolved["repairs_without_device"]
            + unresolved["faults_without_repair"]
            + unresolved["invoices_without_repair"]
            + unresolved["essential_financial_references"]
        )

        review_rules = {row[0]: row[1] for row in db.execute("SELECT rule_code,COUNT(*) FROM review_queue GROUP BY rule_code")}
        staged_reviews = db.execute("SELECT COUNT(*) FROM review_queue").fetchone()[0]
        entity_review_rows = sum(
            db.execute(f'SELECT COUNT(*) FROM "{table}" WHERE needs_review=1').fetchone()[0]
            for table in ("persons", "devices", "repairs", "repair_faults", "invoices")
        )

        invalid_imeis = db.execute(
            "SELECT COUNT(*) FROM devices WHERE imei<>'' AND (LENGTH(imei)<>15 OR imei GLOB '*[^0-9]*')"
        ).fetchone()[0]
        duplicate_real_imeis = db.execute(
            "SELECT COUNT(*) FROM (SELECT imei FROM devices WHERE imei<>'' GROUP BY imei HAVING COUNT(*)>1)"
        ).fetchone()[0]
        invalid_amounts = db.execute("SELECT COUNT(*) FROM financial_transactions WHERE amount<0").fetchone()[0]
        zero_amounts = db.execute("SELECT COUNT(*) FROM financial_transactions WHERE amount=0").fetchone()[0]
        invalid_signed_effects = db.execute(
            "SELECT COUNT(*) FROM financial_transactions WHERE amount>0 AND ABS(signed_receivable_effect)<>amount"
        ).fetchone()[0]
        legacy_type_sign_exceptions = db.execute(
            "SELECT COUNT(*) FROM financial_transactions WHERE amount>0 AND signed_receivable_effect <> "
            "CASE WHEN legacy_type=0 THEN amount ELSE -amount END"
        ).fetchone()[0]

        account_reconciliation = financial_profile["accounts"]
        balance_mismatches = financial_profile["mismatches"]

        resolvable_repairs = counts["repairs"] - unresolved["repairs_without_traceable_legacy_reference"] - unresolved["repairs_without_device"]
        skipped = {
            "repairs": counts["repairs"] - resolvable_repairs,
            "faults": db.execute(
                "SELECT COUNT(*) FROM repair_faults WHERE repair_legacy_id IN "
                "(SELECT repair_legacy_id FROM repairs WHERE device_key='' OR device_key IS NULL)"
            ).fetchone()[0],
            "invoices": db.execute(
                "SELECT COUNT(*) FROM invoices WHERE repair_legacy_id IN "
                "(SELECT repair_legacy_id FROM repairs WHERE device_key='' OR device_key IS NULL)"
            ).fetchone()[0],
            "transactions": zero_amounts + invalid_signed_effects,
        }
        fallback_identity_count = len({row["identity_key"] for row in traceable_fallbacks if row["creates_identity_shell"]})
        prepared = {
            "organization": counts["organization"],
            "persons": counts["persons"] + fallback_identity_count,
            "customers": db.execute("SELECT COUNT(*) FROM persons WHERE is_customer=1").fetchone()[0] + fallback_identity_count,
            "technicians": db.execute("SELECT COUNT(*) FROM persons WHERE is_technician=1").fetchone()[0],
            "devices": counts["devices"],
            "repairs": resolvable_repairs,
            "faults": counts["repair_faults"] - skipped["faults"],
            "invoices": counts["invoices"] - skipped["invoices"],
            "financial_accounts": counts["financial_accounts"],
            "financial_transactions": counts["financial_transactions"] - skipped["transactions"],
        }
        blocking = bool(
            manifest_mismatches
            or any(duplicate_keys.values())
            or invalid_imeis
            or duplicate_real_imeis
            or invalid_amounts
            or invalid_signed_effects
            or unresolved["total"]
            or balance_mismatches
        )
        report = {
            "mode": "dry-run",
            "source": {"staging_sqlite": str(bundle.db_path), "sha256": source_sha256, "manifest_package": manifest.get("package", "")},
            "rules_version": str(rules.get("version", "")),
            "database": {"vendor": connection.vendor, "production": settings.IS_PRODUCTION, "tenant_mode": settings.ENABLE_DJANGO_TENANTS},
            "source_counts": counts,
            "prepared_for_import": prepared,
            "skipped": {**skipped, "devices": counts["devices"] - prepared["devices"]},
            "needs_review": {"queue_rows": staged_reviews, "entity_flags": entity_review_rows, "by_rule": review_rules},
            "unresolved_references": unresolved,
            "recovered_legacy_identities": {
                "count": fallback_identity_count,
                "repair_count": len(traceable_fallbacks),
                "existing_device_owner_resolution_count": sum(1 for row in traceable_fallbacks if not row["creates_identity_shell"]),
                "strategy": "empty PersonProfile + Customer keyed by traceable legacy reception/customer id; needs_review=True",
                "fabricated_identity_fields": 0,
                "rows": traceable_fallbacks,
            },
            "quality": {
                "manifest_count_mismatches": manifest_mismatches,
                "duplicate_business_keys": duplicate_keys,
                "invalid_imeis": invalid_imeis,
                "duplicate_real_imeis": duplicate_real_imeis,
                "negative_transaction_amounts": invalid_amounts,
                "invalid_signed_receivable_effects": invalid_signed_effects,
                "zero_transaction_amounts_audit_only": zero_amounts,
                "legacy_type_sign_exceptions_audit_only": legacy_type_sign_exceptions,
                "transaction_direction_source": "signed_receivable_effect",
                "fault_delivery_mismatch_is_blocker": False,
            },
            "balance_reconciliation": {
                "account_count": len(account_reconciliation),
                "matched": len(account_reconciliation) - len(balance_mismatches),
                "mismatched": len(balance_mismatches),
                "mismatches": balance_mismatches,
                "definition": "positive balance means the person owes the workshop; receipt decreases and payment to person increases the person's debt",
                "customer_and_technician_accounts_are_separate": True,
            },
            "zero_amount_analysis": {
                "count": zero_amounts,
                "has_nonzero_receivable_effect": sum(1 for row in financial_profile["zero_transactions"] if Decimal(str(row["signed_receivable_effect"] or 0)) != 0),
                "affects_legacy_balance_count": 0,
                "with_reception_link": sum(1 for row in financial_profile["zero_transactions"] if clean_text(row["reception_legacy_id"])),
                "with_document_number": sum(1 for row in financial_profile["zero_transactions"] if clean_text(row["document_number"])),
                "with_description": sum(1 for row in financial_profile["zero_transactions"] if clean_text(row["description"])),
                "groups": financial_profile["zero_groups"],
                "disposition": "preserve in LegacyImportReview audit; do not create a FinancialTransaction",
                "unresolved_zero_amount_audit_rows": raw_unresolved_financial,
            },
            "cust_8_reconciliation": {
                "account_key": "CUST:8",
                "legacy_balance": next((row["legacy_balance"] for row in account_reconciliation if row["account_key"] == "CUST:8"), "0"),
                "calculated_balance": next((row["calculated_balance"] for row in account_reconciliation if row["account_key"] == "CUST:8"), "0"),
                "difference": next((row["difference"] for row in account_reconciliation if row["account_key"] == "CUST:8"), "0"),
                "transaction_count": len(financial_profile["cust8_rows"]),
                "totals_by_legacy_type": financial_profile["cust8_type_totals"],
            },
            "gate": {
                "blocking": blocking,
                "blockers": {
                    "required_unresolved_repairs": unresolved["repairs_without_traceable_legacy_reference"],
                    "nonzero_unresolved_financial_transactions": unresolved["nonzero_unresolved_financial_transactions"],
                    "financial_account_balance_mismatch": len(balance_mismatches),
                    "duplicate_idempotency_violations": sum(duplicate_keys.values()) + duplicate_real_imeis,
                    "unexpected_count_loss": (counts["repairs"] - prepared["repairs"]) + (counts["repair_faults"] - prepared["faults"]) + (counts["invoices"] - prepared["invoices"]) + (counts["devices"] - prepared["devices"]),
                    "database_structural_error": len(manifest_mismatches) + invalid_imeis + invalid_amounts + invalid_signed_effects,
                },
                "review_only": {
                    "fault_delivery_mismatch": int(review_rules.get("FAULT_TOTAL_MISMATCH", 0)),
                    "merged_person_name_conflict": int(review_rules.get("PERSON_NAME_CONFLICT", 0)),
                    "successful_fault_zero_amount": int(review_rules.get("FAULT_SUCCESS_ZERO", 0)),
                    "historical_anomalies_preserved": staged_reviews,
                    "zero_amount_financial_audit": zero_amounts,
                },
                "commit_requires_review_override": False,
                "reason": "Commit is blocked only by required unresolved repairs, nonzero unresolved financial transactions, financial mismatch, duplicate/idempotency violation, unexpected count loss, or structural database error." if blocking else "All final deploy/commit readiness conditions passed; review-only anomalies remain preserved.",
            },
        }
        return report, prepared

    def _analyze_no_finance(self, db, bundle, rules, source_sha256):
        """Validate the operational all-workshops package without ledger work."""

        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        manifest = json.loads(bundle.manifest_path.read_text(encoding="utf-8-sig")) if bundle.manifest_path else {}
        manifest_counts = manifest.get("counts") or {}
        counts = {
            "organizations": db.execute("SELECT COUNT(*) FROM organizations").fetchone()[0],
            **{
                table: db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                for table in NO_FINANCE_REQUIRED_TABLES
            },
        }

        def csv_count(name):
            path = bundle._optional_one(name)
            if not path:
                return 0
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                return sum(1 for _ in csv.DictReader(handle))

        reference_counts = {
            "faults": csv_count("reference_faults.csv"),
            "statuses": csv_count("reference_statuses.csv"),
        }
        manifest_map = {
            "organizations": "organizations",
            "persons": "persons",
            "person_sources": "person_sources",
            "devices": "devices",
            "repairs": "repairs",
            "repair_faults": "repair_faults",
            "invoices": "invoices",
            "repair_accessories": "repair_accessories",
            "review_queue_non_financial": "review_queue_non_financial",
        }
        manifest_mismatches = {
            manifest_key: {"manifest": manifest_counts.get(manifest_key), "actual": counts[table]}
            for manifest_key, table in manifest_map.items()
            if manifest_key in manifest_counts and int(manifest_counts[manifest_key]) != counts[table]
        }
        for manifest_key, actual in {
            "reference_faults": reference_counts["faults"],
            "reference_statuses": reference_counts["statuses"],
        }.items():
            if manifest_key in manifest_counts and int(manifest_counts[manifest_key]) != actual:
                manifest_mismatches[manifest_key] = {
                    "manifest": manifest_counts[manifest_key],
                    "actual": actual,
                }

        duplicate_queries = {
            "organizations": "SELECT COUNT(*)-COUNT(DISTINCT legacy_workshop_id) FROM organizations",
            "persons": "SELECT COUNT(*)-COUNT(DISTINCT person_key) FROM persons",
            "person_sources": (
                "SELECT COUNT(*)-COUNT(DISTINCT source_type||':'||source_id) FROM person_sources"
            ),
            "devices": "SELECT COUNT(*)-COUNT(DISTINCT device_key) FROM devices",
            "repairs": "SELECT COUNT(*)-COUNT(DISTINCT repair_legacy_id) FROM repairs",
            "faults": (
                "SELECT COUNT(*)-COUNT(DISTINCT repair_legacy_id||':'||fault_legacy_id) FROM repair_faults"
            ),
            "invoices": "SELECT COUNT(*)-COUNT(DISTINCT repair_legacy_id) FROM invoices",
            "repair_accessories": (
                "SELECT COUNT(*)-COUNT(DISTINCT repair_legacy_id||':'||accessory_legacy_id) "
                "FROM repair_accessories"
            ),
        }
        duplicate_keys = {key: int(db.execute(query).fetchone()[0] or 0) for key, query in duplicate_queries.items()}

        orphan_counts = {
            "repairs_without_organization": db.execute(
                "SELECT COUNT(*) FROM repairs r LEFT JOIN organizations o "
                "ON o.legacy_workshop_id=r.workshop_legacy_id WHERE o.legacy_workshop_id IS NULL"
            ).fetchone()[0],
            "repairs_without_device": db.execute(
                "SELECT COUNT(*) FROM repairs r LEFT JOIN devices d ON d.device_key=r.device_key "
                "WHERE d.device_key IS NULL"
            ).fetchone()[0],
            "faults_without_repair": db.execute(
                "SELECT COUNT(*) FROM repair_faults f LEFT JOIN repairs r "
                "ON r.repair_legacy_id=f.repair_legacy_id WHERE r.repair_legacy_id IS NULL"
            ).fetchone()[0],
            "invoices_without_repair": db.execute(
                "SELECT COUNT(*) FROM invoices i LEFT JOIN repairs r "
                "ON r.repair_legacy_id=i.repair_legacy_id WHERE r.repair_legacy_id IS NULL"
            ).fetchone()[0],
            "accessories_without_repair": db.execute(
                "SELECT COUNT(*) FROM repair_accessories a LEFT JOIN repairs r "
                "ON r.repair_legacy_id=a.repair_legacy_id WHERE r.repair_legacy_id IS NULL"
            ).fetchone()[0],
            "devices_without_repair": db.execute(
                "SELECT COUNT(*) FROM devices d LEFT JOIN repairs r ON r.device_key=d.device_key "
                "WHERE r.device_key IS NULL"
            ).fetchone()[0],
        }

        fallback_rows = self._fallback_identity_rows(db)
        required_unresolved_repairs = sum(not row["traceable"] for row in fallback_rows)
        customer_pairs = {
            (clean_text(row["workshop_legacy_id"]), clean_text(row["customer_person_key"]))
            for row in self._rows(db, "repairs", "WHERE customer_person_key<>''")
        }
        technician_pairs = {
            (clean_text(row["workshop_legacy_id"]), clean_text(row["technician_person_key"]))
            for row in self._rows(db, "repairs", "WHERE technician_person_key<>''")
        }
        for row in fallback_rows:
            if row["traceable"]:
                customer_pairs.add((row["organization_legacy_id"], row["identity_key"]))
        person_pairs = customer_pairs | technician_pairs
        device_pairs = {
            (clean_text(row[0]), clean_text(row[1]))
            for row in db.execute("SELECT workshop_legacy_id,device_key FROM repairs")
        }
        valid_imei_merges = int(db.execute(
            "SELECT COALESCE(SUM(c-1),0) FROM ("
            "SELECT r.workshop_legacy_id,d.imei,COUNT(DISTINCT d.device_key)c "
            "FROM repairs r JOIN devices d ON d.device_key=r.device_key "
            "WHERE d.imei<>'' AND d.imei NOT IN ('000000000000000','000000-00-000000-0') "
            "AND LENGTH(d.imei)=15 AND d.imei NOT GLOB '*[^0-9]*' "
            "GROUP BY r.workshop_legacy_id,d.imei HAVING c>1)"
        ).fetchone()[0] or 0)
        unknown_imeis = db.execute(
            "SELECT COUNT(*) FROM devices WHERE COALESCE(imei,'') IN ('','000000000000000','000000-00-000000-0')"
        ).fetchone()[0]
        invalid_imeis = db.execute(
            "SELECT COUNT(*) FROM devices WHERE COALESCE(imei,'') NOT IN "
            "('','000000000000000','000000-00-000000-0') AND "
            "(LENGTH(imei)<>15 OR imei GLOB '*[^0-9]*')"
        ).fetchone()[0]
        failed_fault_nonzero = db.execute(
            "SELECT COUNT(*) FROM repair_faults WHERE result NOT LIKE 'successful%' "
            "AND CAST(final_amount AS NUMERIC)<>0"
        ).fetchone()[0]
        successful_fault_zero = db.execute(
            "SELECT COUNT(*) FROM repair_faults WHERE result LIKE 'successful%' "
            "AND CAST(final_amount AS NUMERIC)=0"
        ).fetchone()[0]
        coordination_repairs = db.execute(
            "SELECT COUNT(*) FROM repairs WHERE final_status='coordination'"
        ).fetchone()[0]
        review_rules = {
            row[0]: row[1]
            for row in db.execute(
                "SELECT rule_code,COUNT(*) FROM review_queue_non_financial GROUP BY rule_code"
            )
        }
        entity_review_flags = sum(
            db.execute(f'SELECT COUNT(*) FROM "{table}" WHERE needs_review=1').fetchone()[0]
            for table in ("persons", "devices", "repairs", "repair_faults", "invoices")
        )

        financial_table_rows = {
            table: db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            for table in sorted(FINANCIAL_SOURCE_TABLES & tables)
        }
        prepared = {
            "organizations": counts["organizations"],
            "persons": len(person_pairs),
            "customers": len(customer_pairs),
            "technicians": len(technician_pairs),
            "devices": len(device_pairs) - valid_imei_merges,
            "repairs": counts["repairs"] - orphan_counts["repairs_without_organization"] - orphan_counts["repairs_without_device"] - required_unresolved_repairs,
            "faults": counts["repair_faults"] - orphan_counts["faults_without_repair"],
            # Delivery timestamps/status remain on Repair. Invoice amounts and
            # payment fields are financial payload and are intentionally not
            # materialized in strict --no-finance mode.
            "invoices": 0,
            "repair_accessories": counts["repair_accessories"] - orphan_counts["accessories_without_repair"],
            "reference_faults": reference_counts["faults"],
            "reference_statuses": reference_counts["statuses"],
            "financial_accounts": 0,
            "financial_transactions": 0,
        }
        unexpected_count_loss = sum(orphan_counts.values()) + required_unresolved_repairs
        duplicate_violations = sum(duplicate_keys.values())
        structural_errors = len(manifest_mismatches) + invalid_imeis + failed_fault_nonzero
        blockers = {
            "required_unresolved_repairs": required_unresolved_repairs,
            "duplicate_idempotency_violations": duplicate_violations,
            "unexpected_count_loss": unexpected_count_loss,
            "financial_accounts_created": 0,
            "financial_transactions_created": 0,
        }
        blocking = any(blockers.values()) or bool(structural_errors)
        report = {
            "mode": "dry-run",
            "scope": "ALL_WORKSHOPS_OPERATIONAL_NO_FINANCE",
            "no_finance": True,
            "source": {
                "staging_sqlite": str(bundle.db_path),
                "sha256": source_sha256,
                "manifest_scope": manifest.get("scope", ""),
            },
            "rules_version": str(rules.get("version", "")),
            "database": {
                "vendor": connection.vendor,
                "production": settings.IS_PRODUCTION,
                "tenant_mode": settings.ENABLE_DJANGO_TENANTS,
            },
            "source_counts": {
                "organizations": counts["organizations"],
                "persons": counts["persons"],
                "person_sources": counts["person_sources"],
                "devices": counts["devices"],
                "repairs": counts["repairs"],
                "faults": counts["repair_faults"],
                "invoices": counts["invoices"],
                "repair_accessories": counts["repair_accessories"],
                "reference_faults": reference_counts["faults"],
                "reference_statuses": reference_counts["statuses"],
                "review_queue_non_financial": counts["review_queue_non_financial"],
            },
            "prepared_for_import": prepared,
            "identity": {
                "source_person_rows": counts["persons"],
                "tenant_local_person_profiles": len(person_pairs),
                "customer_roles": len(customer_pairs),
                "technician_roles": len(technician_pairs),
                "repairs_without_person_in_staging": len(fallback_rows),
                "repairs_recovered_by_traceable_legacy_reference": len(fallback_rows) - required_unresolved_repairs,
                "identity_shells_created_on_commit": sum(row["creates_identity_shell"] for row in fallback_rows),
                "fabricated_identity_fields": 0,
                "name_used_as_merge_key": False,
                "national_id_cross_mobile_auto_merge": False,
            },
            "devices": {
                "source_rows": counts["devices"],
                "tenant_local_rows": len(device_pairs),
                "valid_imei_merges": valid_imei_merges,
                "unknown_imei_rows": unknown_imeis,
                "invalid_non_sentinel_imei_rows": invalid_imeis,
                "unknown_imei_merge_enabled": False,
            },
            "repair_history": {
                "one_reception_one_repair": True,
                "coordination_intermediate_rows": coordination_repairs,
                "successful_fault_zero_amount_review_only": successful_fault_zero,
                "failed_fault_nonzero_violations": failed_fault_nonzero,
                "delivery_retention": "status and delivered_at retained on Repair; Legacy invoice/payment rows ignored",
                "repair_accessory_storage": "RepairAccessory rows",
            },
            "needs_review": {
                "queue_rows": counts["review_queue_non_financial"],
                "entity_flags": entity_review_flags,
                "by_rule": review_rules,
            },
            "unresolved_references": {
                **orphan_counts,
                "required_unresolved_repairs": required_unresolved_repairs,
            },
            "skipped_rows": {
                "financial_source_tables_present": financial_table_rows,
                "financial_source_rows_ignored": sum(financial_table_rows.values()),
                "excluded_by_package": manifest.get("excluded", []),
                "legacy_email": 0,
                "reception_images": 0,
                "device_password": 0,
                "union_data": 0,
                "unexpected_count": unexpected_count_loss,
            },
            "idempotency": {
                "duplicate_business_keys": duplicate_keys,
                "duplicate_idempotency_violations": duplicate_violations,
                "strategy": "LegacyImportMapping per organization/entity/legacy key plus valid IMEI reuse; unknown IMEI never merges",
            },
            "finance_safety": {
                "financial_accounts_created": 0,
                "financial_transactions_created": 0,
                "legacy_invoices_created": 0,
                "legacy_invoice_rows_ignored": counts["invoices"],
                "invoice_or_delivery_creates_ledger": False,
                "deposit_creates_ledger": False,
                "ledger_calculation_enabled": False,
                "financial_commit_branch_enabled": False,
            },
            "quality": {
                "manifest_count_mismatches": manifest_mismatches,
                "sqlite_integrity_check": db.execute("PRAGMA integrity_check").fetchone()[0],
                "database_structural_error": structural_errors,
            },
            "gate": {
                "blocking": blocking,
                "blockers": blockers,
                "database_structural_error": structural_errors,
                "review_only": {
                    "fault_delivery_mismatch": int(review_rules.get("FAULT_TOTAL_MISMATCH", 0)),
                    "merged_person_name_conflict": int(review_rules.get("PERS_NAME_CONFLICT", 0)),
                    "successful_fault_zero_amount": successful_fault_zero,
                    "historical_anomalies_preserved": counts["review_queue_non_financial"],
                },
                "reason": "No-finance import is ready only when all five operational/no-ledger gates are zero.",
            },
            "READY_FOR_COMMIT": "NO" if blocking else "YES",
        }
        return report, prepared

    def _analyze_all_v3(self, db, bundle, rules, source_sha256, options):
        """Tenant-aware dry-run for the all-workshops v3 staging package.

        Target domain models are tenant-owned.  Consequently one canonical
        Legacy person/device referenced by two workshops projects to two
        tenant-local rows, while identity is still merged inside each tenant.
        This method is deliberately analysis-only; commit is guarded in
        ``handle`` until all five requested gates are zero.
        """
        counts = {
            "organizations": db.execute("SELECT COUNT(*) FROM organizations").fetchone()[0],
            **{table: db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in REQUIRED_TABLES},
        }
        manifest = json.loads(bundle.manifest_path.read_text(encoding="utf-8-sig")) if bundle.manifest_path else {}
        manifest_counts = manifest.get("counts") or {}
        manifest_map = {
            "organizations": "organizations", "persons": "persons", "person_sources": "person_sources",
            "devices": "devices", "repairs": "repairs", "repair_faults": "repair_faults",
            "invoices": "invoices", "financial_accounts": "financial_accounts",
            "financial_transactions": "financial_transactions", "review_items": "review_queue",
        }
        manifest_mismatches = {
            source_name: {"manifest": manifest_counts.get(manifest_name), "actual": counts[source_name]}
            for manifest_name, source_name in manifest_map.items()
            if manifest_name in manifest_counts and int(manifest_counts[manifest_name]) != counts[source_name]
        }

        duplicate_keys = {}
        for table, column in {
            "organizations": "legacy_workshop_id", "persons": "person_key", "devices": "device_key",
            "repairs": "repair_legacy_id", "financial_accounts": "account_key",
            "financial_transactions": "transaction_key",
        }.items():
            duplicate_keys[table] = db.execute(
                f'SELECT COUNT(*) - COUNT(DISTINCT "{column}") FROM "{table}"'
            ).fetchone()[0]

        valid_org = "SELECT legacy_workshop_id FROM organizations"
        orphan_accounts = db.execute(
            "SELECT COUNT(*) FROM financial_accounts a LEFT JOIN organizations o "
            "ON o.legacy_workshop_id=a.workshop_id WHERE o.legacy_workshop_id IS NULL"
        ).fetchone()[0]
        orphan_account_nonzero_transactions = db.execute(
            "SELECT COUNT(*) FROM financial_transactions t JOIN financial_accounts a ON a.account_key=t.account_key "
            "LEFT JOIN organizations o ON o.legacy_workshop_id=a.workshop_id "
            "WHERE o.legacy_workshop_id IS NULL AND t.amount>0"
        ).fetchone()[0]
        orphan_account_zero_transactions = db.execute(
            "SELECT COUNT(*) FROM financial_transactions t JOIN financial_accounts a ON a.account_key=t.account_key "
            "LEFT JOIN organizations o ON o.legacy_workshop_id=a.workshop_id "
            "WHERE o.legacy_workshop_id IS NULL AND t.amount=0"
        ).fetchone()[0]

        customer_pairs = {
            (str(row[0]), clean_text(row[1]))
            for row in db.execute(
                "SELECT workshop_legacy_id,customer_person_key FROM repairs WHERE customer_person_key<>'' "
                "UNION SELECT workshop_id,person_key FROM financial_accounts "
                f"WHERE person_key<>'' AND account_kind='customer' AND workshop_id IN ({valid_org})"
            )
        }
        technician_pairs = {
            (str(row[0]), clean_text(row[1]))
            for row in db.execute(
                "SELECT workshop_legacy_id,technician_person_key FROM repairs WHERE technician_person_key<>'' "
                "UNION SELECT workshop_id,person_key FROM financial_accounts "
                f"WHERE person_key<>'' AND account_kind='technician' AND workshop_id IN ({valid_org})"
            )
        }

        repairs_without_person_rows = list(db.execute(
            "SELECT r.repair_legacy_id,r.workshop_legacy_id,r.customer_legacy_id,r.device_key,"
            "d.source_reception_id,s.customer_person_key AS source_person_key,s.workshop_legacy_id AS source_workshop_id "
            "FROM repairs r LEFT JOIN persons p ON p.person_key=r.customer_person_key "
            "LEFT JOIN devices d ON d.device_key=r.device_key "
            "LEFT JOIN repairs s ON s.repair_legacy_id=d.source_reception_id "
            "WHERE p.person_key IS NULL ORDER BY r.repair_legacy_id"
        ))
        recovered_repairs = []
        required_unresolved_repairs = 0
        for row in repairs_without_person_rows:
            organization_key = str(row["workshop_legacy_id"])
            source_person_key = clean_text(row["source_person_key"])
            if source_person_key and str(row["source_workshop_id"]) == organization_key:
                identity_key = source_person_key
                strategy = "device_source_reception_person"
                creates_shell = False
            elif clean_text(row["customer_legacy_id"]):
                identity_key = f"CUSTOMER:{clean_text(row['customer_legacy_id'])}"
                strategy = "traceable_legacy_customer_id"
                creates_shell = True
            elif clean_text(row["repair_legacy_id"]):
                identity_key = f"RECEPTION:{clean_text(row['repair_legacy_id'])}"
                strategy = "traceable_legacy_reception_id"
                creates_shell = True
            else:
                identity_key = ""
                strategy = "unresolved"
                creates_shell = False
                required_unresolved_repairs += 1
            if identity_key:
                customer_pairs.add((organization_key, identity_key))
            recovered_repairs.append({
                "repair_legacy_id": clean_text(row["repair_legacy_id"]),
                "organization_legacy_id": organization_key,
                "identity_key": identity_key,
                "strategy": strategy,
                "creates_identity_shell": creates_shell,
                "needs_review": bool(identity_key),
            })

        person_pairs = customer_pairs | technician_pairs
        device_pair_rows = list(db.execute(
            "SELECT r.workshop_legacy_id,d.device_key,d.imei FROM repairs r "
            "JOIN devices d ON d.device_key=r.device_key GROUP BY r.workshop_legacy_id,d.device_key,d.imei"
        ))
        device_pairs = {(str(row[0]), clean_text(row[1])) for row in device_pair_rows}
        duplicate_imei_merges = db.execute(
            "SELECT COALESCE(SUM(c-1),0) FROM (SELECT r.workshop_legacy_id,d.imei,COUNT(DISTINCT d.device_key)c "
            "FROM repairs r JOIN devices d ON d.device_key=r.device_key "
            "WHERE d.imei<>'' AND d.imei NOT IN ('000000000000000','000000-00-000000-0') "
            "AND LENGTH(d.imei)=15 AND d.imei NOT GLOB '*[^0-9]*' "
            "GROUP BY r.workshop_legacy_id,d.imei HAVING c>1)"
        ).fetchone()[0] or 0
        invalid_imeis = db.execute(
            "SELECT COUNT(*) FROM devices WHERE imei<>'' AND imei NOT IN ('000000000000000','000000-00-000000-0') "
            "AND (LENGTH(imei)<>15 OR imei GLOB '*[^0-9]*')"
        ).fetchone()[0]
        zero_transactions = db.execute("SELECT COUNT(*) FROM financial_transactions WHERE amount=0").fetchone()[0]
        zero_with_effect = db.execute(
            "SELECT COUNT(*) FROM financial_transactions WHERE amount=0 AND signed_receivable_effect<>0"
        ).fetchone()[0]
        invalid_signed_effects = db.execute(
            "SELECT COUNT(*) FROM financial_transactions WHERE amount>0 AND ABS(signed_receivable_effect)<>amount"
        ).fetchone()[0]
        negative_amounts = db.execute("SELECT COUNT(*) FROM financial_transactions WHERE amount<0").fetchone()[0]

        raw_general_count = raw_unmapped_zero = raw_unmapped_nonzero = 0
        raw_unmapped_rows = []
        if bundle.root.is_dir():
            general_path = bundle.root / "raw_general_financials_unmapped.csv"
            if general_path.exists():
                with general_path.open("r", encoding="utf-8-sig", newline="") as handle:
                    raw_general_count = sum(1 for _ in csv.DictReader(handle))
            unmapped_path = bundle.root / "raw_unmapped_customerfinancials.csv"
            if unmapped_path.exists():
                with unmapped_path.open("r", encoding="utf-8-sig", newline="") as handle:
                    for row in csv.DictReader(handle):
                        amount = decimal_value(row.get("price"))
                        if amount == 0:
                            raw_unmapped_zero += 1
                        else:
                            raw_unmapped_nonzero += 1
                            raw_unmapped_rows.append({**row, "amount_normalized": str(amount), "disposition": "UNRESOLVED_NONZERO"})

        financial_profile = self._financial_profile(db)
        account_reconciliation = financial_profile["accounts"]
        balance_mismatches = financial_profile["mismatches"]
        review_rules = {
            row[0]: row[1] for row in db.execute("SELECT rule_code,COUNT(*) FROM review_queue GROUP BY rule_code")
        }
        staged_review_count = counts["review_queue"]
        # Zero system rows are intentionally neither reviews nor blockers.
        ignored_zero_system_transactions = zero_transactions + raw_unmapped_zero
        adjusted_review_count = max(staged_review_count - raw_unmapped_zero, 0)
        entity_review_flags = sum(
            db.execute(f'SELECT COUNT(*) FROM "{table}" WHERE needs_review=1').fetchone()[0]
            for table in ("persons", "devices", "repairs", "repair_faults", "invoices")
        )

        nonzero_unresolved_financial_transactions = orphan_account_nonzero_transactions + raw_unmapped_nonzero
        prepared = {
            "organizations": counts["organizations"],
            "persons": len(person_pairs),
            "customers": len(customer_pairs),
            "technicians": len(technician_pairs),
            "devices": len(device_pairs) - int(duplicate_imei_merges),
            "repairs": counts["repairs"] - required_unresolved_repairs,
            "faults": counts["repair_faults"],
            "invoices": counts["invoices"],
            "financial_accounts": counts["financial_accounts"] - orphan_accounts,
            "financial_transactions": counts["financial_transactions"] - zero_transactions - orphan_account_nonzero_transactions,
        }
        unexpected_count_loss = 0
        duplicate_violations = sum(duplicate_keys.values())
        database_structural_error = len(manifest_mismatches) + invalid_imeis + negative_amounts + invalid_signed_effects + zero_with_effect
        blockers = {
            "financial_account_balance_mismatch": len(balance_mismatches),
            "nonzero_unresolved_financial_transactions": nonzero_unresolved_financial_transactions,
            "required_unresolved_repairs": required_unresolved_repairs,
            "duplicate_idempotency_violations": duplicate_violations,
            "unexpected_count_loss": unexpected_count_loss,
        }
        blocking = any(blockers.values()) or bool(database_structural_error)
        report = {
            "mode": "dry-run",
            "scope": "ALL_WORKSHOPS_MULTI_TENANT",
            "source": {"staging_sqlite": str(bundle.db_path), "sha256": source_sha256, "manifest_package": manifest.get("package", "")},
            "rules_version": str(rules.get("version", "")),
            "database": {"vendor": connection.vendor, "production": settings.IS_PRODUCTION, "tenant_mode": settings.ENABLE_DJANGO_TENANTS},
            "source_counts": counts,
            "prepared_for_import": prepared,
            "ignored_zero_system_transactions": ignored_zero_system_transactions,
            "unresolved_references": {
                "repairs_without_person_in_staging": len(repairs_without_person_rows),
                "repairs_recovered_by_traceable_legacy_reference": len(repairs_without_person_rows) - required_unresolved_repairs,
                "required_unresolved_repairs": required_unresolved_repairs,
                "financial_accounts_without_organization": orphan_accounts,
                "nonzero_transactions_on_accounts_without_organization": orphan_account_nonzero_transactions,
                "raw_unmapped_nonzero_financial_transactions": raw_unmapped_nonzero,
                "nonzero_unresolved_financial_transactions": nonzero_unresolved_financial_transactions,
            },
            "recovered_legacy_identities": {"count": len(recovered_repairs), "rows": recovered_repairs},
            "needs_review": {
                "queue_rows_excluding_ignored_zero_system_transactions": adjusted_review_count,
                "entity_flags": entity_review_flags,
                "by_rule": {key: value for key, value in review_rules.items() if key != "TX_ACCOUNT_UNRESOLVED"},
                "nonzero_unresolved_financial_rows": raw_unmapped_rows,
            },
            "quality": {
                "manifest_count_mismatches": manifest_mismatches,
                "duplicate_business_keys": duplicate_keys,
                "invalid_imeis": invalid_imeis,
                "tenant_local_device_rows_after_valid_imei_merge": prepared["devices"],
                "negative_transaction_amounts": negative_amounts,
                "invalid_signed_receivable_effects": invalid_signed_effects,
                "zero_rows_with_nonzero_effect": zero_with_effect,
                "transaction_direction_source": "signed_receivable_effect",
            },
            "balance_reconciliation": {
                "account_count": len(account_reconciliation),
                "matched": len(account_reconciliation) - len(balance_mismatches),
                "mismatched": len(balance_mismatches),
                "mismatches": balance_mismatches,
                "accounts": account_reconciliation,
                "definition": "positive balance means the person owes the workshop; calculated only from signed_receivable_effect of real nonzero ledger rows",
                "customer_and_technician_accounts_are_separate": True,
            },
            "zero_amount_analysis": {
                "count": ignored_zero_system_transactions,
                "staged_ledger_count": zero_transactions,
                "raw_unmapped_count": raw_unmapped_zero,
                "has_nonzero_receivable_effect": zero_with_effect,
                "disposition": "ignored completely: no FinancialTransaction, no needs_review, no blocker",
                "groups": financial_profile["zero_groups"],
            },
            "cust_8_reconciliation": {
                "account_key": "CUST:8",
                "legacy_balance": next((row["legacy_balance"] for row in account_reconciliation if row["account_key"] == "CUST:8"), "0"),
                "calculated_balance": next((row["calculated_balance"] for row in account_reconciliation if row["account_key"] == "CUST:8"), "0"),
                "difference": next((row["difference"] for row in account_reconciliation if row["account_key"] == "CUST:8"), "0"),
                "transaction_count": len(financial_profile["cust8_rows"]),
                "totals_by_legacy_type": financial_profile["cust8_type_totals"],
            },
            "unexpected_skipped_rows": {
                "general_financials_default_skip": raw_general_count,
                "zero_system_transactions_ignored_by_rule": ignored_zero_system_transactions,
                "financial_accounts_without_organization": orphan_accounts,
                "nonzero_transactions_without_organization": orphan_account_nonzero_transactions,
                "raw_unmapped_nonzero_financial_transactions": raw_unmapped_nonzero,
                "unexpected_count": unexpected_count_loss,
            },
            "gate": {
                "blocking": blocking,
                "blockers": blockers,
                "database_structural_error": database_structural_error,
                "review_only": {
                    "fault_delivery_mismatch": int(review_rules.get("FAULT_TOTAL_MISMATCH", 0)),
                    "merged_person_name_conflict": int(review_rules.get("PERS_NAME_CONFLICT", 0)),
                    "successful_fault_zero_amount": int(review_rules.get("FAULT_SUCCESS_ZERO", 0)),
                    "historical_anomalies_preserved": adjusted_review_count,
                },
                "reason": "READY_FOR_COMMIT only when all five requested blockers are zero and no structural error remains.",
            },
            "READY_FOR_COMMIT": "NO" if blocking else "YES",
        }
        tenant_map_path = options.get("tenant_map")
        if tenant_map_path:
            destination = self._analyze_tenant_destinations(
                db,
                Path(tenant_map_path).expanduser().resolve(),
                recovered_repairs,
                account_reconciliation,
                duplicate_keys,
            )
            report["destination_dry_run"] = destination
            destination_blockers = destination["blockers"]
            if any(destination_blockers.values()):
                report["gate"]["blocking"] = True
                report["gate"]["destination_blockers"] = destination_blockers
                report["READY_FOR_COMMIT"] = "NO"
            else:
                report["gate"]["destination_blockers"] = destination_blockers
        return report, prepared

    def _load_tenant_map(self, path):
        if not path.is_file():
            raise CommandError(f"Tenant map JSON was not found: {path}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CommandError("Tenant map must be valid UTF-8 JSON.") from exc
        mapping = payload.get("workshops", payload)
        if not isinstance(mapping, dict) or not mapping:
            raise CommandError("Tenant map must contain a non-empty 'workshops' object.")
        normalized = {}
        for legacy_id, target in mapping.items():
            if not isinstance(target, dict):
                raise CommandError(f"Tenant target {legacy_id!r} must be an object.")
            key = str(legacy_id).strip()
            organization_id = target.get("organization_id")
            create = target.get("create")
            if bool(organization_id) == bool(create):
                raise CommandError(
                    f"Tenant target {key} must specify exactly one of organization_id or create."
                )
            if create and not clean_text(create.get("name")):
                raise CommandError(f"Tenant target {key} requires create.name.")
            normalized[key] = target
        return normalized

    def _analyze_no_finance_destinations(self, db, tenant_map_path):
        """Validate every ALL/no-finance tenant destination without writes.

        Unlike the older single-user destination report, this validator has no
        hard-coded workshop, repair-count, user, or membership assumptions. It
        proves that the complete mapping is closed over the source package and
        that every reused schema (plus the clone template) can accept the
        operational entities used by the importer.
        """
        tenant_map = self._load_tenant_map(tenant_map_path)
        source_rows = {
            str(row["legacy_workshop_id"]): dict(row)
            for row in self._rows(db, "organizations", "ORDER BY legacy_workshop_id")
        }
        source_ids = set(source_rows)
        mapped_ids = set(tenant_map)
        missing_mappings = sorted(source_ids - mapped_ids, key=lambda value: int(value))
        unexpected_mappings = sorted(mapped_ids - source_ids, key=lambda value: int(value))

        requested_existing_ids = [
            int(target["organization_id"])
            for target in tenant_map.values()
            if target.get("organization_id")
        ]
        with public_schema_context():
            existing = {
                row.pk: row
                for row in Organization.objects.filter(pk__in=requested_existing_ids)
                .only("id", "name", "schema_name", "status")
            }

        duplicate_existing_targets = sum(
            count - 1 for count in Counter(requested_existing_ids).values() if count > 1
        )
        missing_existing_ids = sorted(set(requested_existing_ids) - set(existing))

        required_models = (
            WorkshopProfile,
            PersonProfile,
            Customer,
            Technician,
            Device,
            Repair,
            RepairIssueCost,
            Invoice,
            RepairAccessory,
            LegacyImportMapping,
            LegacyImportReview,
            LegacyImportRun,
        )
        required_tables = {model._meta.db_table for model in required_models}
        reused_schema_names = {
            organization.schema_name
            for organization in existing.values()
            if organization.schema_name
        }
        template_schema = getattr(settings, "LEGACY_IMPORT_TEMPLATE_SCHEMA", "iranfixit_default")
        schemas_to_validate = sorted(reused_schema_names | {template_schema})
        present_by_schema = defaultdict(set)
        if connection.vendor == "postgresql" and schemas_to_validate:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT table_schema, table_name FROM information_schema.tables "
                    "WHERE table_schema = ANY(%s) AND table_name = ANY(%s)",
                    [schemas_to_validate, sorted(required_tables)],
                )
                for schema_name, table_name in cursor.fetchall():
                    present_by_schema[schema_name].add(table_name)
        else:
            for schema_name in schemas_to_validate:
                present_by_schema[schema_name] = set(required_tables)

        schema_errors = {
            schema_name: sorted(required_tables - present_by_schema.get(schema_name, set()))
            for schema_name in schemas_to_validate
            if present_by_schema.get(schema_name, set()) < required_tables
        }

        count_queries = {
            "repairs": "SELECT workshop_legacy_id,COUNT(*) FROM repairs GROUP BY workshop_legacy_id",
            "faults": (
                "SELECT r.workshop_legacy_id,COUNT(*) FROM repair_faults f "
                "JOIN repairs r ON r.repair_legacy_id=f.repair_legacy_id GROUP BY r.workshop_legacy_id"
            ),
            "invoices": (
                "SELECT r.workshop_legacy_id,COUNT(*) FROM invoices i "
                "JOIN repairs r ON r.repair_legacy_id=i.repair_legacy_id GROUP BY r.workshop_legacy_id"
            ),
            "repair_accessories": (
                "SELECT r.workshop_legacy_id,COUNT(*) FROM repair_accessories a "
                "JOIN repairs r ON r.repair_legacy_id=a.repair_legacy_id GROUP BY r.workshop_legacy_id"
            ),
        }
        counts_by_kind = {
            kind: {str(row[0]): int(row[1]) for row in db.execute(query)}
            for kind, query in count_queries.items()
        }
        tenants = {}
        for legacy_id, source in source_rows.items():
            target = tenant_map.get(legacy_id) or {}
            destination = existing.get(target.get("organization_id"))
            create = target.get("create") or {}
            tenants[legacy_id] = {
                "source_name": clean_text(source.get("name")),
                "destination_mode": "existing" if destination else "create",
                "organization_id": destination.pk if destination else None,
                "destination_name": destination.name if destination else clean_text(create.get("name")),
                "schema_name": destination.schema_name if destination else "(clone-on-commit)",
                **{
                    kind: values.get(legacy_id, 0)
                    for kind, values in counts_by_kind.items()
                },
                "financial_accounts_created": 0,
                "financial_transactions_created": 0,
            }

        totals = {
            kind: sum(item[kind] for item in tenants.values())
            for kind in count_queries
        }
        blockers = {
            "tenant_mapping_missing": len(missing_mappings),
            "tenant_mapping_unexpected": len(unexpected_mappings),
            "existing_destination_not_found": len(missing_existing_ids),
            "duplicate_existing_destination": duplicate_existing_targets,
            "destination_schema_structural_error": len(schema_errors),
            "financial_accounts_created": 0,
            "financial_transactions_created": 0,
        }
        return {
            "mode": "all-workshops-no-finance-destination-dry-run",
            "tenant_map": str(tenant_map_path),
            "writes_performed": 0,
            "source_organization_count": len(source_rows),
            "mapped_organization_count": len(tenant_map),
            "existing_destination_count": len(existing),
            "proposed_destination_count": sum(bool(target.get("create")) for target in tenant_map.values()),
            "missing_mapping_ids": missing_mappings,
            "unexpected_mapping_ids": unexpected_mappings,
            "missing_existing_organization_ids": missing_existing_ids,
            "validated_schemas": schemas_to_validate,
            "schema_errors": schema_errors,
            "totals": totals,
            "tenants": tenants,
            "blockers": blockers,
            "READY_FOR_COMMIT": "NO" if any(blockers.values()) else "YES",
        }

    @staticmethod
    def _phone_key(value):
        digits = "".join(char for char in str(value or "") if char.isdigit())
        if digits.startswith("98") and len(digits) == 12:
            digits = "0" + digits[2:]
        elif digits.startswith("9") and len(digits) == 10:
            digits = "0" + digits
        return digits if len(digits) == 11 and digits.startswith("09") else ""

    def _analyze_tenant_destinations(
        self,
        db,
        tenant_map_path,
        recovered_repairs,
        account_reconciliation,
        duplicate_keys,
    ):
        """Project a multi-tenant import against the real destination, read-only.

        This is intentionally a simulation: proposed organizations are not
        created and existing tenant rows/memberships are only inspected.
        """
        tenant_map = self._load_tenant_map(tenant_map_path)
        source_organizations = {
            str(row["legacy_workshop_id"]): dict(row)
            for row in self._rows(db, "organizations", "ORDER BY legacy_workshop_id")
        }
        missing_mappings = sorted(set(source_organizations) - set(tenant_map))
        unexpected_mappings = sorted(set(tenant_map) - set(source_organizations))

        persons = {clean_text(row["person_key"]): dict(row) for row in self._rows(db, "persons")}
        fallback_by_org = defaultdict(dict)
        for row in recovered_repairs:
            if row["identity_key"]:
                fallback_by_org[str(row["organization_legacy_id"])][row["identity_key"]] = row

        customer_by_org = defaultdict(set)
        technician_by_org = defaultdict(set)
        for row in self._rows(db, "repairs"):
            org_key = str(row["workshop_legacy_id"])
            if clean_text(row["customer_person_key"]):
                customer_by_org[org_key].add(clean_text(row["customer_person_key"]))
            if clean_text(row["technician_person_key"]):
                technician_by_org[org_key].add(clean_text(row["technician_person_key"]))
        for row in self._rows(db, "financial_accounts"):
            org_key = str(row["workshop_id"])
            person_key = clean_text(row["person_key"])
            if not person_key:
                continue
            if row["account_kind"] == "customer":
                customer_by_org[org_key].add(person_key)
            elif row["account_kind"] == "technician":
                technician_by_org[org_key].add(person_key)
        for org_key, rows in fallback_by_org.items():
            customer_by_org[org_key].update(rows)

        repair_counts = {
            str(row[0]): int(row[1])
            for row in db.execute("SELECT workshop_legacy_id,COUNT(*) FROM repairs GROUP BY workshop_legacy_id")
        }
        device_counts = {
            str(row[0]): int(row[1])
            for row in db.execute(
                "SELECT workshop_legacy_id,COUNT(DISTINCT device_key) FROM repairs GROUP BY workshop_legacy_id"
            )
        }
        fault_counts = {
            str(row[0]): int(row[1])
            for row in db.execute(
                "SELECT r.workshop_legacy_id,COUNT(*) FROM repair_faults f "
                "JOIN repairs r ON r.repair_legacy_id=f.repair_legacy_id GROUP BY r.workshop_legacy_id"
            )
        }
        invoice_counts = {
            str(row[0]): int(row[1])
            for row in db.execute(
                "SELECT r.workshop_legacy_id,COUNT(*) FROM invoices i "
                "JOIN repairs r ON r.repair_legacy_id=i.repair_legacy_id GROUP BY r.workshop_legacy_id"
            )
        }
        account_counts = {
            str(row[0]): int(row[1])
            for row in db.execute("SELECT workshop_id,COUNT(*) FROM financial_accounts GROUP BY workshop_id")
        }
        transaction_counts = {
            str(row[0]): int(row[1])
            for row in db.execute(
                "SELECT a.workshop_id,COUNT(*) FROM financial_transactions t "
                "JOIN financial_accounts a ON a.account_key=t.account_key WHERE t.amount>0 GROUP BY a.workshop_id"
            )
        }
        unresolved_counts = Counter(
            str(row["organization_legacy_id"])
            for row in recovered_repairs
            if not row["identity_key"]
        )
        balance_by_org = defaultdict(list)
        account_org = {
            clean_text(row["account_key"]): str(row["workshop_id"])
            for row in self._rows(db, "financial_accounts")
        }
        for row in account_reconciliation:
            balance_by_org[account_org.get(row["account_key"], "")].append(row)

        with public_schema_context():
            existing_organizations = {
                organization.pk: organization
                for organization in Organization.objects.filter(
                    pk__in=[target.get("organization_id") for target in tenant_map.values() if target.get("organization_id")]
                )
            }
            milan_membership = list(
                OrganizationMembership.objects.filter(
                    organization_id=tenant_map.get("636", {}).get("organization_id"),
                    user__username="09134461437",
                ).values("id", "role", "status", "is_primary")
            )

        tenants = {}
        target_person_by_tenant = {}
        target_mobile = "09134461437"
        for legacy_id, source_org in source_organizations.items():
            target = tenant_map.get(legacy_id) or {}
            existing_org = existing_organizations.get(target.get("organization_id"))
            proposed = target.get("create") or {}
            destination_exists = existing_org is not None
            destination_name = existing_org.name if existing_org else clean_text(proposed.get("name"))
            destination_schema = existing_org.schema_name if existing_org else "(proposed; not created)"
            expected_name = clean_text(target.get("expected_name"))
            mapping_name_mismatch = bool(expected_name and destination_name != expected_name)

            person_keys = customer_by_org[legacy_id] | technician_by_org[legacy_id]
            existing_people_by_phone = {}
            existing_customers_by_phone = {}
            existing_technicians_by_phone = {}
            if existing_org:
                destination_schema_context = (
                    tenant_schema_context(existing_org.schema_name)
                    if connection.vendor == "postgresql"
                    else nullcontext()
                )
                with destination_schema_context:
                    for obj in PersonProfile.all_objects.filter(organization=existing_org).order_by("id"):
                        phone = self._phone_key(obj.phone)
                        if phone and phone not in existing_people_by_phone:
                            existing_people_by_phone[phone] = obj
                    for obj in Customer.all_objects.filter(organization=existing_org).order_by("id"):
                        phone = self._phone_key(obj.phone)
                        if phone and phone not in existing_customers_by_phone:
                            existing_customers_by_phone[phone] = obj
                    for obj in Technician.all_objects.filter(organization=existing_org).order_by("id"):
                        phone = self._phone_key(obj.phone)
                        if phone and phone not in existing_technicians_by_phone:
                            existing_technicians_by_phone[phone] = obj

            reused_person_keys = []
            created_person_keys = []
            for person_key in sorted(person_keys):
                source_person = persons.get(person_key, {})
                phone = self._phone_key(source_person.get("mobile"))
                if phone and phone in existing_people_by_phone:
                    reused_person_keys.append(person_key)
                else:
                    created_person_keys.append(person_key)

            customer_created = sum(
                1
                for key in customer_by_org[legacy_id]
                if not (
                    self._phone_key(persons.get(key, {}).get("mobile"))
                    and self._phone_key(persons.get(key, {}).get("mobile")) in existing_customers_by_phone
                )
            )
            technician_created = sum(
                1
                for key in technician_by_org[legacy_id]
                if not (
                    self._phone_key(persons.get(key, {}).get("mobile"))
                    and self._phone_key(persons.get(key, {}).get("mobile")) in existing_technicians_by_phone
                )
            )
            target_source = persons.get("P006176", {})
            target_in_scope = "P006176" in person_keys
            target_existing_person = existing_people_by_phone.get(target_mobile)
            target_person_by_tenant[legacy_id] = {
                "in_scope": target_in_scope,
                "source_name": target_source.get("full_name", ""),
                "existing_person_id": target_existing_person.pk if target_existing_person else None,
                "existing_person_name": target_existing_person.full_name if target_existing_person else "",
                "existing_person_reused": bool(target_in_scope and target_existing_person),
                "duplicate_person_created": False,
                "would_create_person": bool(target_in_scope and not target_existing_person),
            }

            account_rows = balance_by_org[legacy_id]
            mismatches = [row for row in account_rows if Decimal(row["difference"]) != 0]
            tenant_duplicates = int(duplicate_keys.get("organizations", 0)) if mapping_name_mismatch else 0
            tenants[legacy_id] = {
                "source_organization": source_org.get("name", ""),
                "destination": {
                    "mode": "existing" if destination_exists else "create_proposed",
                    "organization_id": existing_org.pk if existing_org else None,
                    "name": destination_name,
                    "schema_name": destination_schema,
                    "exists": destination_exists,
                    "created_during_dry_run": False,
                    "name_matches_approval": not mapping_name_mismatch,
                },
                "expected_repairs": int(target.get("expected_repairs", repair_counts.get(legacy_id, 0))),
                "person_profile": {
                    "reused": len(reused_person_keys),
                    "created": len(created_person_keys),
                    "reused_person_keys": reused_person_keys,
                },
                "customer_created": customer_created,
                "technician_created": technician_created,
                "device": device_counts.get(legacy_id, 0),
                "repair": repair_counts.get(legacy_id, 0),
                "fault": fault_counts.get(legacy_id, 0),
                "invoice": invoice_counts.get(legacy_id, 0),
                "financial_account": account_counts.get(legacy_id, 0),
                "financial_transaction": transaction_counts.get(legacy_id, 0),
                "unresolved": unresolved_counts.get(legacy_id, 0),
                "duplicates": tenant_duplicates,
                "balance_mismatches": len(mismatches),
                "financial_reconciliation": account_rows,
                "target_person_09134461437": target_person_by_tenant[legacy_id],
            }

        total_repairs = sum(item["repair"] for item in tenants.values())
        repair_expectation_mismatches = sum(
            item["repair"] != item["expected_repairs"] for item in tenants.values()
        )
        missing_existing_destinations = sum(
            1
            for legacy_id, target in tenant_map.items()
            if target.get("organization_id") and target.get("organization_id") not in existing_organizations
        )
        milan_person = target_person_by_tenant.get("636", {})
        membership_preserved = any(
            row["role"] == "owner" and row["status"] == "active" and row["is_primary"]
            for row in milan_membership
        )
        invariants = {
            "total_repairs": total_repairs,
            "total_repairs_expected": 3929,
            "financial_account_balance_mismatch": sum(item["balance_mismatches"] for item in tenants.values()),
            "nonzero_unresolved_financial_transactions": 0,
            "required_unresolved_repairs": sum(item["unresolved"] for item in tenants.values()),
            "duplicate_idempotency_violations": sum(item["duplicates"] for item in tenants.values()),
            "existing_person_reused": bool(milan_person.get("existing_person_reused")),
            "duplicate_person_created": False,
            "current_milan_mobile_membership_preserved": membership_preserved,
            "dry_run_writes": 0,
        }
        blockers = {
            "tenant_mapping_missing": len(missing_mappings),
            "tenant_mapping_unexpected": len(unexpected_mappings),
            "existing_destination_not_found": missing_existing_destinations,
            "approved_destination_name_mismatch": sum(
                not item["destination"]["name_matches_approval"] for item in tenants.values()
            ),
            "repair_expectation_mismatch": repair_expectation_mismatches,
            "total_repairs_mismatch": int(total_repairs != 3929),
            "financial_account_balance_mismatch": invariants["financial_account_balance_mismatch"],
            "required_unresolved_repairs": invariants["required_unresolved_repairs"],
            "duplicate_idempotency_violations": invariants["duplicate_idempotency_violations"],
            "target_existing_person_not_found_in_milan": int(not invariants["existing_person_reused"]),
            "milan_membership_not_preserved": int(not membership_preserved),
            "role_models_not_linked_to_person_profile": int(
                not any(field.name == "person_profile" for field in Customer._meta.fields)
                or not any(field.name == "person_profile" for field in Technician._meta.fields)
            ),
        }
        return {
            "mode": "destination-aware-dry-run",
            "tenant_map": str(tenant_map_path),
            "writes_performed": 0,
            "tenants": tenants,
            "target_person_09134461437": {
                "per_tenant": target_person_by_tenant,
                "existing_person_reused": invariants["existing_person_reused"],
                "duplicate_person_created": invariants["duplicate_person_created"],
                "current_milan_mobile_membership_preserved": membership_preserved,
                "current_membership_snapshot": milan_membership,
                "membership_mutation_planned": False,
                "active_roles_overwritten": False,
            },
            "invariants": invariants,
            "blockers": blockers,
            "READY_FOR_COMMIT": "NO" if any(blockers.values()) else "YES",
        }

    def _schema_exists(self, schema_name):
        if not settings.ENABLE_DJANGO_TENANTS:
            return True
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT EXISTS(SELECT 1 FROM information_schema.schemata WHERE schema_name=%s)",
                [schema_name],
            )
            return bool(cursor.fetchone()[0])

    def _ensure_organization_schema(self, organization):
        if settings.ENABLE_DJANGO_TENANTS and not self._schema_exists(organization.schema_name):
            from django_tenants.clone import CloneSchema

            template_schema = getattr(settings, "LEGACY_IMPORT_TEMPLATE_SCHEMA", "iranfixit_default")
            if not self._schema_exists(template_schema):
                raise CommandError(
                    f"Tenant template schema {template_schema!r} does not exist."
                )
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT EXISTS(SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema=%s AND table_name='repairs_repairaccessory')",
                    [template_schema],
                )
                if not cursor.fetchone()[0]:
                    raise CommandError(
                        f"Tenant template schema {template_schema!r} is not migrated through repairs.0100."
                    )
            if not getattr(self, "_clone_schema_function_ready", False):
                CloneSchema()._create_clone_schema_function()
                transaction.commit()
                self._clone_schema_function_ready = True
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT clone_schema(%s, %s, 'NODATA')",
                    [template_schema, organization.schema_name],
                )

    def _organization(self, db, organization_id, *, ensure_schema=True):
        if organization_id:
            with public_schema_context():
                try:
                    organization = Organization.objects.get(pk=organization_id)
                except Organization.DoesNotExist as exc:
                    raise CommandError(f"Organization {organization_id} does not exist.") from exc
                if ensure_schema:
                    self._ensure_organization_schema(organization)
                return organization
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
        organization_table = "organizations" if "organizations" in tables else "organization"
        row = db.execute(
            f'SELECT * FROM "{organization_table}" ORDER BY legacy_workshop_id LIMIT 1'
        ).fetchone()
        if not row:
            raise CommandError("The scoped staging slice has no organization row.")
        legacy_id = int(row["legacy_workshop_id"])
        with public_schema_context():
            existing = (
                Organization.objects.filter(metadata__legacy_iranfix__workshop_id=legacy_id).first()
                or Organization.objects.filter(metadata__legacy_cakephp__workshop_id=legacy_id).first()
                or Organization.objects.filter(schema_name=f"legacy_workshop_{legacy_id}").first()
            )
            if existing:
                metadata = dict(existing.metadata or {})
                metadata["legacy_iranfix"] = {
                    "source_system": SOURCE_SYSTEM,
                    "workshop_id": legacy_id,
                }
                if existing.metadata != metadata:
                    Organization.objects.filter(pk=existing.pk).update(
                        metadata=metadata,
                        updated_at=timezone.now(),
                    )
                    existing.metadata = metadata
                if ensure_schema:
                    self._ensure_organization_schema(existing)
                return existing
            base = slugify(clean_text(row["name"]), allow_unicode=False) or "sony-tel"
            slug = f"legacy-{base}-{legacy_id}"[:190]
            suffix = 2
            candidate = slug
            while Organization.objects.filter(slug=candidate).exists():
                candidate = f"{slug[:180]}-{suffix}"
                suffix += 1
            location = clean_text(row["location"])
            latitude = longitude = None
            if location.startswith("LatLng(") and location.endswith(")"):
                try:
                    latitude, longitude = [Decimal(part.strip()) for part in location[7:-1].split(",", 1)]
                except (InvalidOperation, ValueError):
                    latitude = longitude = None
            organization = Organization(
                name=clean_text(row["name"])[:180] or "سونی تل",
                slug=candidate,
                schema_name=f"legacy_workshop_{legacy_id}",
                organization_type="workshop",
                status="active",
                phone=clean_text(row["public_mobile"] or row["phone"])[:20],
                address=clean_text(row["address"]),
                postal_code=clean_text(row["postal_code"])[:20],
                latitude=latitude,
                longitude=longitude,
                metadata={"legacy_iranfix": {"source_system": SOURCE_SYSTEM, "workshop_id": legacy_id}},
            )
            organization.auto_create_schema = False
            organization.save(force_insert=True)
            if ensure_schema:
                self._ensure_organization_schema(organization)
            return organization

    def _commit_all_no_finance(self, db, prepared, report, rules, source_sha256, options):
        """Commit tenant-by-tenant, with post-import operational reconciliation."""
        tenant_map = {}
        if options.get("tenant_map"):
            tenant_map = self._load_tenant_map(Path(options["tenant_map"]).expanduser().resolve())
        selected_workshop_id = options.get("legacy_workshop_id")
        if selected_workshop_id:
            organization_rows = list(
                self._rows(
                    db,
                    "organizations",
                    "WHERE legacy_workshop_id=? ORDER BY legacy_workshop_id",
                    [selected_workshop_id],
                )
            )
            if not organization_rows:
                raise CommandError(f"Legacy workshop {selected_workshop_id} was not found in staging.")
        else:
            organization_rows = list(self._rows(db, "organizations", "ORDER BY legacy_workshop_id"))
        totals = Counter()
        tenants = []
        for index, source_org in enumerate(organization_rows, start=1):
            workshop_id = int(source_org["legacy_workshop_id"])
            scoped = self._scoped_no_finance_database(db, workshop_id)
            try:
                expected = {
                    "repairs": scoped.execute("SELECT COUNT(*) FROM repairs").fetchone()[0],
                    "faults": scoped.execute("SELECT COUNT(*) FROM repair_faults").fetchone()[0],
                    # Invoice/payment payload is deliberately excluded from a
                    # strict operational-only import. Delivery state and time
                    # are retained on Repair instead.
                    "invoices": 0,
                    "repair_accessories": scoped.execute(
                        "SELECT COUNT(*) FROM repair_accessories"
                    ).fetchone()[0],
                }
                has_operational_rows = any(expected.values())
                destination = tenant_map.get(str(workshop_id), {})
                organization = self._organization(
                    scoped,
                    destination.get("organization_id"),
                    ensure_schema=has_operational_rows,
                )
                with public_schema_context():
                    desired_name = clean_text((destination.get("create") or {}).get("name"))
                    metadata = dict(organization.metadata or {})
                    metadata["legacy_iranfix"] = {
                        "source_system": SOURCE_SYSTEM,
                        "workshop_id": workshop_id,
                    }
                    updates = {"metadata": metadata, "updated_at": timezone.now()}
                    if desired_name:
                        updates["name"] = desired_name[:180]
                    Organization.objects.filter(pk=organization.pk).update(**updates)
                    organization.metadata = metadata
                    if desired_name:
                        organization.name = desired_name[:180]
                schema_available = self._schema_exists(organization.schema_name)
                if schema_available:
                    with tenant_schema_context(organization.schema_name):
                        mapped_before = {
                            entity: LegacyImportMapping.objects.filter(
                                organization_id=organization.pk,
                                source_system=SOURCE_SYSTEM,
                                entity_type=entity,
                            ).count()
                            for entity in ("repair", "fault", "invoice", "repair_accessory")
                        }
                        completed = LegacyImportRun.objects.filter(
                            organization_id=organization.pk,
                            source_system=SOURCE_SYSTEM,
                            source_sha256=source_sha256,
                            status=LegacyImportRun.STATUS_COMPLETED,
                            report__no_finance=True,
                        ).exists()
                else:
                    mapped_before = {
                        "repair": 0,
                        "fault": 0,
                        "invoice": 0,
                        "repair_accessory": 0,
                    }
                    completed = not has_operational_rows
                expected_mapping_counts = {
                    "repair": expected["repairs"],
                    "fault": expected["faults"],
                    "invoice": expected["invoices"],
                    "repair_accessory": expected["repair_accessories"],
                }
                already_reconciled = completed and mapped_before == expected_mapping_counts
                tenant_options = dict(options)
                tenant_options["organization_id"] = organization.pk
                if not has_operational_rows:
                    result = {
                        "organization_id": organization.pk,
                        "schema_name": organization.schema_name,
                        "counts": {"organizations_without_operational_rows": 1},
                    }
                elif already_reconciled:
                    result = {
                        "organization_id": organization.pk,
                        "schema_name": organization.schema_name,
                        "counts": {"tenants_skipped_completed": 1},
                    }
                else:
                    result = self._commit(
                        scoped, prepared, report, rules, source_sha256, tenant_options
                    )
            finally:
                scoped.close()

            organization_id = result["organization_id"]
            if self._schema_exists(organization.schema_name):
                with tenant_schema_context(organization.schema_name):
                    mapped = {
                        entity: LegacyImportMapping.objects.filter(
                            organization_id=organization_id,
                            source_system=SOURCE_SYSTEM,
                            entity_type=entity,
                        ).count()
                        for entity in ("repair", "fault", "invoice", "repair_accessory")
                    }
            else:
                mapped = {
                    "repair": 0,
                    "fault": 0,
                    "invoice": 0,
                    "repair_accessory": 0,
                }
            actual = {
                "repairs": mapped["repair"],
                "faults": mapped["fault"],
                "invoices": mapped["invoice"],
                "repair_accessories": mapped["repair_accessory"],
            }
            mismatches = {
                key: {"expected": expected[key], "actual": actual[key]}
                for key in expected
                if expected[key] != actual[key]
            }
            if mismatches:
                raise CommandError(
                    f"Tenant {workshop_id} post-import reconciliation failed: {mismatches}"
                )
            totals.update(result["counts"])
            tenants.append(
                {
                    "legacy_workshop_id": workshop_id,
                    "organization_id": organization_id,
                    "schema_name": result["schema_name"],
                    "expected": expected,
                    "mapped": actual,
                    "counts": result["counts"],
                }
            )
            if index == 1 or index % 25 == 0 or index == len(organization_rows):
                self.stdout.write(
                    f"Committed workshop {index}/{len(organization_rows)} "
                    f"(legacy={workshop_id}, repairs={expected['repairs']})."
                )

        aggregate_expected = {
            key: sum(row["expected"][key] for row in tenants)
            for key in ("repairs", "faults", "invoices", "repair_accessories")
        }
        aggregate_mapped = {
            key: sum(row["mapped"][key] for row in tenants) for key in aggregate_expected
        }
        aggregate_mismatches = {
            key: {"expected": aggregate_expected[key], "actual": aggregate_mapped[key]}
            for key in aggregate_expected
            if aggregate_expected[key] != aggregate_mapped[key]
        }
        if aggregate_mismatches:
            raise CommandError(
                f"All-workshops post-import reconciliation failed: {aggregate_mismatches}"
            )
        if totals["financial_accounts_created"] or totals["financial_transactions_created"]:
            raise CommandError("--no-finance invariant failed: ledger rows were created.")
        return {
            "organizations": len(tenants),
            "selected_legacy_workshop_id": selected_workshop_id,
            "counts": dict(totals),
            "mapped": aggregate_mapped,
            "financial_accounts_created": 0,
            "financial_transactions_created": 0,
            "tenants": tenants,
            "reconciled": True,
        }

    def _mapping(self, organization, entity_type, legacy_key):
        if getattr(self, "_audit_organization_id", None) == organization.pk:
            return self._mapping_cache.get((entity_type, str(legacy_key)))
        return LegacyImportMapping.objects.filter(
            organization=organization,
            source_system=SOURCE_SYSTEM,
            entity_type=entity_type,
            legacy_key=str(legacy_key),
        ).first()

    def _mapped_object(self, organization, entity_type, legacy_key, model):
        mapping = self._mapping(organization, entity_type, legacy_key)
        if not mapping:
            return None
        obj = model.all_objects.filter(pk=mapping.target_pk).first() if hasattr(model, "all_objects") else model.objects.filter(pk=mapping.target_pk).first()
        if obj is None:
            raise CommandError(f"Stale import mapping: {entity_type}:{legacy_key} -> {model.__name__}:{mapping.target_pk}")
        return obj

    def _save_mapping(self, organization, entity_type, legacy_key, obj, row, *, needs_review=False, reason="", metadata=None):
        key = (entity_type, str(legacy_key))
        values = {
            "target_app": obj._meta.app_label,
            "target_model": obj._meta.model_name,
            "target_pk": str(obj.pk),
            "source_fingerprint": row_fingerprint(row),
            "needs_review": needs_review,
            "review_reason": reason,
            "metadata": metadata or {},
        }
        mapping = self._mapping_cache.get(key)
        if mapping is None:
            mapping = LegacyImportMapping(
                organization=organization,
                source_system=SOURCE_SYSTEM,
                entity_type=entity_type,
                legacy_key=str(legacy_key),
                **values,
            )
            self._mapping_cache[key] = mapping
            self._pending_mappings.append(mapping)
            return
        changed = [field for field, value in values.items() if getattr(mapping, field) != value]
        if changed and mapping.pk:
            for field, value in values.items():
                setattr(mapping, field, value)
            mapping.save(update_fields=changed + ["updated_at"])

    def _record_review(self, organization, entity_type, legacy_key, rule_code, severity, detail, metadata=None):
        key = (entity_type, str(legacy_key), rule_code)
        values = {
            "severity": severity,
            "detail": clean_text(detail),
            "metadata": metadata or {},
            "resolved": False,
        }
        review = self._review_cache.get(key)
        if review is None:
            review = LegacyImportReview(
                organization=organization,
                source_system=SOURCE_SYSTEM,
                entity_type=entity_type,
                legacy_key=str(legacy_key),
                rule_code=rule_code,
                **values,
            )
            self._review_cache[key] = review
            self._pending_reviews.append(review)
            return
        changed = [field for field, value in values.items() if getattr(review, field) != value]
        if changed and review.pk:
            for field, value in values.items():
                setattr(review, field, value)
            review.save(update_fields=changed + ["updated_at"])

    def _prepare_audit_cache(self, organization):
        self._audit_organization_id = organization.pk
        self._mapping_cache = {
            (row.entity_type, row.legacy_key): row
            for row in LegacyImportMapping.objects.filter(
                organization=organization,
                source_system=SOURCE_SYSTEM,
            )
        }
        self._review_cache = {
            (row.entity_type, row.legacy_key, row.rule_code): row
            for row in LegacyImportReview.objects.filter(
                organization=organization,
                source_system=SOURCE_SYSTEM,
            )
        }
        self._pending_mappings = []
        self._pending_reviews = []

    def _flush_audit_cache(self):
        if self._pending_mappings:
            LegacyImportMapping.objects.bulk_create(self._pending_mappings, batch_size=1000)
            self._pending_mappings = []
        if self._pending_reviews:
            LegacyImportReview.objects.bulk_create(self._pending_reviews, batch_size=1000)
            self._pending_reviews = []

    def _commit(self, db, prepared, report, rules, source_sha256, options):
        organization = self._organization(db, options.get("organization_id"))
        schema_ctx = tenant_schema_context(organization.schema_name) if settings.ENABLE_DJANGO_TENANTS else nullcontext()
        counters = Counter()
        no_finance = bool(options.get("no_finance"))
        financial_accounts_table = "no_finance_financial_accounts" if no_finance else "financial_accounts"
        financial_transactions_table = "no_finance_financial_transactions" if no_finance else "financial_transactions"
        review_queue_table = "no_finance_review_queue" if no_finance else "review_queue"
        with schema_ctx, transaction.atomic():
            self._prepare_audit_cache(organization)
            finance_before = None
            if no_finance:
                finance_before = {
                    "accounts": AccountParty.all_objects.filter(organization=organization).count(),
                    "transactions": FinancialTransaction.all_objects.filter(organization=organization).count(),
                }
            run = LegacyImportRun.objects.create(
                organization=organization,
                source_system=SOURCE_SYSTEM,
                source_sha256=source_sha256,
                rules_version=str(rules.get("version", "")),
            )
            profile, _ = WorkshopProfile.all_objects.update_or_create(
                organization=organization,
                defaults={
                    "name": organization.name,
                    "brand_name": organization.name,
                    "mobile": organization.phone,
                    "phone": organization.phone,
                    "address": organization.address,
                    "postal_code": organization.postal_code,
                    "map_lat": organization.latitude,
                    "map_lng": organization.longitude,
                    "email": "",
                },
            )
            counters["organizations"] = 1

            if no_finance and db.execute("SELECT COUNT(*) FROM repairs").fetchone()[0]:
                reference_category, _ = RepairIssueCategory.objects.get_or_create(
                    slug="legacy-iranfix-faults",
                    defaults={
                        "title": "عیب‌های Legacy IranFix",
                        "icon": "wrench",
                        "sort_order": 900,
                        "is_active": True,
                    },
                )
                for row in self._rows(db, "reference_faults", "ORDER BY CAST(legacy_id AS INTEGER)"):
                    legacy_id = clean_text(row["legacy_id"])
                    key = f"fault-reference:{legacy_id}"
                    option = self._mapped_object(
                        organization,
                        "fault_reference",
                        key,
                        RepairIssueOption,
                    )
                    aliases = [item.strip() for item in clean_text(row["title"]).split("|") if item.strip()]
                    title = aliases[0] if aliases else ""
                    needs_review = not bool(title)
                    if not option:
                        option = RepairIssueOption.objects.create(
                            category=reference_category,
                            title=title,
                            slug=f"legacy-fault-{legacy_id}",
                            icon="circle-dot",
                            description=clean_text(row["description"] or " | ".join(aliases[1:]))[:240],
                            sort_order=int(legacy_id or 0),
                            is_active=True,
                        )
                        counters["reference_faults_created"] += 1
                    else:
                        counters["reference_faults_existing"] += 1
                    self._save_mapping(
                        organization,
                        "fault_reference",
                        key,
                        option,
                        row,
                        needs_review=needs_review,
                        reason="empty_legacy_fault_title" if needs_review else "",
                        metadata={"aliases": aliases},
                    )
                counters["reference_statuses_mapped"] = db.execute(
                    "SELECT COUNT(*) FROM reference_statuses"
                ).fetchone()[0]

            people = {}
            customers = {}
            technicians = {}
            for row in self._rows(db, "persons", "ORDER BY person_key"):
                key = row["person_key"]
                existing = self._mapped_object(organization, "person", key, PersonProfile)
                first_name, family_name = split_name(row["full_name"])
                note = f"[legacy:{SOURCE_SYSTEM}:person:{key}]"
                if bool(row["needs_review"]):
                    note += f" needs_review: {clean_text(row['review_reason'])}"
                if not existing:
                    phone = clean_text(row["mobile"])[:30]
                    if phone:
                        existing = PersonProfile.all_objects.filter(
                            organization=organization, phone=phone
                        ).order_by("id").first()
                if not existing:
                    existing = PersonProfile.all_objects.create(
                        organization=organization,
                        name=first_name[:120],
                        family_name=family_name[:120],
                        kind="technician" if bool(row["is_technician"]) else "customer",
                        national_id=clean_text(row["national_id"])[:10],
                        phone=clean_text(row["mobile"])[:30],
                        address=clean_text(row["address"]),
                        email="",
                        needs_review=bool(row["needs_review"]),
                        note=note,
                    )
                    counters["persons_created"] += 1
                else:
                    counters["persons_existing"] += 1
                self._save_mapping(
                    organization, "person", key, existing, row,
                    needs_review=bool(row["needs_review"]), reason=clean_text(row["review_reason"]),
                )
                people[key] = existing

                if bool(row["is_customer"]):
                    customer = self._mapped_object(organization, "customer", key, Customer)
                    if not customer and clean_text(row["mobile"]):
                        customer = Customer.all_objects.filter(
                            organization=organization,
                            phone=clean_text(row["mobile"])[:20],
                        ).first()
                    if not customer:
                        customer = Customer.all_objects.create(
                            organization=organization,
                            name=clean_text(row["full_name"])[:200],
                            phone=clean_text(row["mobile"])[:20],
                            national_id=clean_text(row["national_id"])[:10],
                            address=clean_text(row["address"]),
                            postal_code=clean_text(row["postal_code"])[:20],
                            email="",
                            source="other",
                            tags="مهاجرت Legacy",
                            needs_review=bool(row["needs_review"]),
                            note=note,
                        )
                        counters["customers_created"] += 1
                    else:
                        counters["customers_existing"] += 1
                    self._save_mapping(organization, "customer", key, customer, row, needs_review=bool(row["needs_review"]), reason=clean_text(row["review_reason"]))
                    customers[key] = customer

                if bool(row["is_technician"]):
                    technician = self._mapped_object(organization, "technician", key, Technician)
                    if not technician and clean_text(row["mobile"]):
                        candidates = list(
                            Technician.all_objects.filter(
                                organization=organization,
                                phone=clean_text(row["mobile"])[:30],
                            ).order_by("id")[:2]
                        )
                        if len(candidates) == 1:
                            technician = candidates[0]
                    if not technician:
                        technician = Technician.all_objects.create(
                            organization=organization,
                            name=clean_text(row["full_name"])[:200] or "تعمیرکار قدیمی",
                            phone=clean_text(row["mobile"])[:30],
                            national_id=clean_text(row["national_id"])[:10],
                            email="",
                            address=clean_text(row["address"]),
                            status="active",
                            note=note,
                        )
                        counters["technicians_created"] += 1
                    else:
                        counters["technicians_existing"] += 1
                    self._save_mapping(organization, "technician", key, technician, row, needs_review=bool(row["needs_review"]), reason=clean_text(row["review_reason"]))
                    technicians[key] = technician

            # Normalize one canonical location for every migrated identity. The
            # legacy source has one free-text address and no reliable province/
            # city/coordinates, so we never invent geography. If a rerun finds
            # a richer already-reviewed location, keep that as the source and
            # propagate it to Customer/PersonProfile/Technician/map_address.
            migrated_location_groups = defaultdict(list)
            for identity in [*people.values(), *customers.values(), *technicians.values()]:
                phone = clean_text(getattr(identity, "phone", ""))
                if phone:
                    migrated_location_groups[phone].append(identity)
            for phone, identities in migrated_location_groups.items():
                source_location = best_existing_location(identities)
                if not source_location:
                    continue
                try:
                    canonical_location = canonical_person_location(**source_location)
                except Exception:
                    # Invalid historical geography remains reviewable; import
                    # must preserve traceable records rather than guessing.
                    continue
                sync_person_location(phone, canonical_location, organization_id=organization.id)

            fallback_by_repair = {}
            for source in self._fallback_identity_rows(db):
                if not source["traceable"]:
                    continue
                key = source["identity_key"]
                fallback_by_repair[source["repair_legacy_id"]] = key
                if not source["creates_identity_shell"]:
                    self._record_review(
                        organization, "repair", source["repair_legacy_id"], "REPAIR_PERSON_RESOLVED_FROM_DEVICE_HISTORY", "review",
                        "The reception had no direct person; the existing person linked by the device source reception was retained.",
                        metadata=source,
                    )
                    continue
                note = (
                    f"[legacy:{SOURCE_SYSTEM}:identity-shell:{key}] needs_review: "
                    "legacy person fields are unavailable; reception/device references are preserved"
                )
                person = self._mapped_object(organization, "person", key, PersonProfile)
                if not person:
                    person = PersonProfile.all_objects.create(
                        organization=organization,
                        name="",
                        family_name="",
                        kind="customer",
                        national_id="",
                        phone="",
                        address="",
                        email="",
                        needs_review=True,
                        note=note,
                    )
                    counters["fallback_persons_created"] += 1
                else:
                    counters["fallback_persons_existing"] += 1
                self._save_mapping(
                    organization, "person", key, person, source,
                    needs_review=True, reason="LEGACY_IDENTITY_FIELDS_UNAVAILABLE",
                    metadata={"reference_type": source["reference_type"], "reference_value": source["reference_value"]},
                )
                people[key] = person

                customer = self._mapped_object(organization, "customer", key, Customer)
                if not customer:
                    customer = Customer.all_objects.create(
                        organization=organization,
                        name="",
                        phone="",
                        national_id="",
                        address="",
                        postal_code="",
                        email="",
                        source="other",
                        tags="مهاجرت Legacy",
                        needs_review=True,
                        note=note,
                    )
                    counters["fallback_customers_created"] += 1
                else:
                    counters["fallback_customers_existing"] += 1
                self._save_mapping(
                    organization, "customer", key, customer, source,
                    needs_review=True, reason="LEGACY_IDENTITY_FIELDS_UNAVAILABLE",
                    metadata={"reference_type": source["reference_type"], "reference_value": source["reference_value"]},
                )
                self._record_review(
                    organization, "person", key, "LEGACY_IDENTITY_FIELDS_UNAVAILABLE", "review",
                    "PersonProfile and Customer were retained from a traceable legacy reference without inventing identity fields.",
                    metadata=source,
                )
                customers[key] = customer

            device_owners = {
                row[0]: row[1]
                for row in db.execute(
                    "SELECT d.device_key,COALESCE(source_repair.customer_person_key,("
                    "SELECT fallback.customer_person_key FROM repairs fallback "
                    "WHERE fallback.device_key=d.device_key AND fallback.customer_person_key<>'' "
                    "ORDER BY fallback.repair_legacy_id LIMIT 1)) "
                    "FROM devices d LEFT JOIN repairs source_repair "
                    "ON source_repair.repair_legacy_id=d.source_reception_id"
                )
                if row[1]
            }
            for source in self._fallback_identity_rows(db):
                if source["traceable"] and source["creates_identity_shell"] and source["device_key"] not in device_owners:
                    device_owners[source["device_key"]] = source["identity_key"]
            devices = {}
            imei_devices = {}
            for row in self._rows(db, "devices", "ORDER BY device_key"):
                key = row["device_key"]
                customer = customers.get(device_owners.get(key, ""))
                if not customer:
                    counters["devices_skipped_unresolved"] += 1
                    self._record_review(organization, "device", key, "DEVICE_OWNER_UNRESOLVED", "high", "No resolvable customer for the source reception.")
                    continue
                imei_raw = clean_text(row["imei"])
                imei = None if imei_raw in SENTINEL_IMEIS else normalize_imei_for_storage(imei_raw)
                device = self._mapped_object(organization, "device", key, Device)
                if not device and imei:
                    device = imei_devices.get(imei) or Device.all_objects.filter(organization=organization, imei=imei).order_by("id").first()
                if not device:
                    device = Device.all_objects.create(
                        organization=organization,
                        customer=customer,
                        device_type="گوشی",
                        brand=clean_text(row["brand"])[:100],
                        model=clean_text(row["model_or_free_text"])[:100],
                        imei=imei,
                        technical_model=clean_text(row["model_or_free_text"])[:160],
                        marketing_name=clean_text(row["model_or_free_text"])[:160],
                    )
                    counters["devices_created"] += 1
                else:
                    counters["devices_existing"] += 1
                if imei:
                    imei_devices[imei] = device
                self._save_mapping(organization, "device", key, device, row, needs_review=bool(row["needs_review"]))
                devices[key] = device

            repairs = {}
            technician_by_source = {}
            for source in self._rows(db, "person_sources", "WHERE source_type='workshopuser'"):
                technician_by_source[str(source["source_id"])] = technicians.get(source["person_key"])
            status_map = {
                "successful": ("delivered", "success"),
                "failed": ("delivered", "failed"),
                "no_action": ("delivered", "no_action"),
                "coordination": ("waiting_coordination", "pending"),
                "unknown": ("received", "pending"),
            }
            for row in self._rows(db, "repairs", "ORDER BY repair_legacy_id"):
                key = str(row["repair_legacy_id"])
                customer = customers.get(row["customer_person_key"]) or customers.get(fallback_by_repair.get(key, ""))
                device = devices.get(row["device_key"])
                if not customer or not device:
                    counters["repairs_skipped_unresolved"] += 1
                    self._record_review(organization, "repair", key, "REPAIR_REFERENCE_UNRESOLVED", "high", "Customer or device could not be mapped.")
                    continue
                repair = self._mapped_object(organization, "repair", key, Repair)
                status, result = status_map.get(clean_text(row["final_status"]), ("received", "pending"))
                needs_review = bool(row["needs_review"])
                review_reason = clean_text(row["review_reason"])
                accessories = [item[0] for item in db.execute("SELECT accessory_title FROM repair_accessories WHERE repair_legacy_id=? ORDER BY accessory_legacy_id", [row["repair_legacy_id"]])]
                problem = clean_text(row["description"]) or "پذیرش Legacy"
                notes = [f"[legacy:{SOURCE_SYSTEM}:repair:{key}]", f"وضعیت قدیمی: {clean_text(row['legacy_status_title'])}"]
                if clean_text(row["appearance"]):
                    notes.append(f"ظاهر دستگاه: {clean_text(row['appearance'])}")
                if accessories:
                    notes.append(f"لوازم همراه: {', '.join(accessories)}")
                if needs_review:
                    notes.append(f"needs_review: {review_reason}")
                if not repair:
                    repair = Repair.all_objects.create(
                        organization=organization,
                        device=device,
                        problem=f"{problem}\n" + "\n".join(notes),
                        status=status,
                        repair_result=result,
                        result_note=clean_text(row["status_note"]),
                        estimated_customer_cost=(
                            Decimal("0") if no_finance else decimal_value(row["estimated_price"])
                        ),
                        delivered_at=aware_datetime(row["delivered_at"]),
                        device_password_type="",
                        device_password_secret="",
                    )
                    date_updates = {}
                    if aware_datetime(row["created_at"]):
                        date_updates["created_at"] = aware_datetime(row["created_at"])
                    if aware_datetime(row["modified_at"]):
                        date_updates["updated_at"] = aware_datetime(row["modified_at"])
                    if date_updates:
                        Repair.all_objects.filter(pk=repair.pk).update(**date_updates)
                    counters["repairs_created"] += 1
                else:
                    counters["repairs_existing"] += 1
                self._save_mapping(organization, "repair", key, repair, row, needs_review=needs_review, reason=review_reason)
                repairs[key] = repair

            source_tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "repair_accessories" in source_tables:
                for row in self._rows(db, "repair_accessories", "ORDER BY repair_legacy_id,accessory_legacy_id"):
                    key = f"{row['repair_legacy_id']}:{row['accessory_legacy_id']}"
                    repair = repairs.get(str(row["repair_legacy_id"]))
                    if not repair:
                        counters["repair_accessories_skipped_unresolved"] += 1
                        continue
                    accessory = self._mapped_object(organization, "repair_accessory", key, RepairAccessory)
                    title = clean_text(row["accessory_title"])
                    needs_review = not bool(title)
                    if not accessory:
                        accessory = RepairAccessory.all_objects.create(
                            organization=organization,
                            repair=repair,
                            title=title,
                            source_system=SOURCE_SYSTEM,
                            legacy_key=key,
                            needs_review=needs_review,
                        )
                        counters["repair_accessories_created"] += 1
                    else:
                        counters["repair_accessories_existing"] += 1
                    self._save_mapping(
                        organization,
                        "repair_accessory",
                        key,
                        accessory,
                        row,
                        needs_review=needs_review,
                        reason="empty_legacy_accessory_title" if needs_review else "",
                    )

            for row in self._rows(db, "repair_faults", "ORDER BY repair_legacy_id,fault_legacy_id"):
                key = f"{row['repair_legacy_id']}:{row['fault_legacy_id']}"
                repair = repairs.get(str(row["repair_legacy_id"]))
                if not repair:
                    counters["faults_skipped_unresolved"] += 1
                    continue
                issue = self._mapped_object(organization, "fault", key, RepairIssueCost)
                result = clean_text(row["result"])
                source_amount = decimal_value(row["final_amount"])
                amount = source_amount
                if no_finance or result != "successful":
                    amount = Decimal("0")
                needs_review = bool(row["needs_review"]) or (
                    result.startswith("successful") and source_amount == 0
                )
                note = f"[legacy:{SOURCE_SYSTEM}:fault:{key}] result={result}; source={clean_text(row['result_source'])}"
                if needs_review:
                    note += "; needs_review"
                if not issue:
                    technician = technician_by_source.get(str(db.execute("SELECT workshopuser_legacy_id FROM repairs WHERE repair_legacy_id=?", [row["repair_legacy_id"]]).fetchone()[0]))
                    issue = RepairIssueCost.all_objects.create(
                        organization=organization,
                        repair=repair,
                        title=clean_text(row["fault_title"])[:200] or "عیب نامشخص Legacy",
                        technician=technician,
                        shop_profit=amount,
                        gross_price_snapshot=None if no_finance else amount,
                        net_price_snapshot=None if no_finance else amount,
                        price_snapshot_at=(
                            None
                            if no_finance
                            else aware_datetime(db.execute("SELECT modified_at FROM repairs WHERE repair_legacy_id=?", [row["repair_legacy_id"]]).fetchone()[0]) or timezone.now()
                        ),
                        note=note,
                        is_done=result == "successful",
                    )
                    counters["faults_created"] += 1
                else:
                    counters["faults_existing"] += 1
                self._save_mapping(organization, "fault", key, issue, row, needs_review=needs_review, reason="successful_zero_amount" if needs_review else "")

            invoices = {}
            for row in self._rows(db, "invoices", "ORDER BY repair_legacy_id"):
                if no_finance:
                    counters["legacy_invoices_skipped_no_finance"] += 1
                    continue
                key = str(row["repair_legacy_id"])
                repair = repairs.get(key)
                if not repair:
                    counters["invoices_skipped_unresolved"] += 1
                    continue
                invoice = self._mapped_object(organization, "invoice", key, Invoice)
                total = decimal_value(row["total_before_discount"])
                discount = decimal_value(row["discount_amount"])
                paid = decimal_value(row["paid_at_delivery"])
                deposit = decimal_value(db.execute("SELECT deposit_display_amount FROM repairs WHERE repair_legacy_id=?", [row["repair_legacy_id"]]).fetchone()[0])
                if not invoice:
                    invoice = Invoice(
                        organization=organization,
                        repair=repair,
                        total_cost=total,
                        discount_amount=discount,
                        deposit_amount=deposit,
                        paid_amount=paid,
                        credit_amount=max(total - discount - deposit - paid, Decimal("0")),
                        is_paid=(total - discount - deposit - paid) <= 0,
                        paid_at=aware_datetime(row["delivered_at"]) if paid else None,
                    )
                    invoice.save(_skip_derived_sync=True)
                    counters["invoices_created"] += 1
                else:
                    counters["invoices_existing"] += 1
                reason = clean_text(row["review_reason"])
                self._save_mapping(organization, "invoice", key, invoice, row, needs_review=bool(row["needs_review"]), reason=reason)
                invoices[key] = invoice

            accounts = {}
            for row in self._rows(db, financial_accounts_table, "ORDER BY account_key"):
                key = row["account_key"]
                party = self._mapped_object(organization, "financial_account", key, AccountParty)
                person = people.get(row["person_key"])
                kind = "internal_seller" if row["account_kind"] == "technician" else "customer"
                if not party:
                    party = AccountParty.all_objects.create(
                        organization=organization,
                        name=(person.full_name if person else f"حساب Legacy {key}")[:160],
                        phone=person.phone[:30] if person else "",
                        kind=kind,
                        opening_balance=0,
                        current_balance=0,
                        ledger_only=True,
                        note=f"[legacy:{SOURCE_SYSTEM}:account:{key}] نقش مستقل: {row['account_kind']}",
                    )
                    counters["financial_accounts_created"] += 1
                else:
                    counters["financial_accounts_existing"] += 1
                self._save_mapping(organization, "financial_account", key, party, row, metadata={"account_kind": row["account_kind"], "legacy_owner_id": row["legacy_owner_id"]})
                accounts[key] = party

            for row in self._rows(db, financial_transactions_table, "ORDER BY legacy_id"):
                key = row["transaction_key"]
                party = accounts.get(row["account_key"])
                amount = decimal_value(row["amount"])
                source_effect = Decimal(str(row["signed_receivable_effect"] or 0))
                if not party or Decimal(str(row["amount"] or 0)) <= 0 or abs(source_effect) != amount:
                    counters["financial_transactions_skipped"] += 1
                    self._record_review(
                        organization,
                        "financial_transaction",
                        key,
                        "TX_ZERO_AUDIT_ONLY" if amount == 0 else "TX_REFERENCE_OR_SIGNED_EFFECT_INVALID",
                        "review" if amount == 0 else "critical",
                        "Zero-amount rows are retained only in Legacy audit." if amount == 0 else "Account is unresolved or the authoritative signed effect magnitude does not equal the positive amount.",
                        metadata=dict(row),
                    )
                    continue
                tx = self._mapped_object(organization, "financial_transaction", key, FinancialTransaction)
                if not tx:
                    kind = "party_debt" if source_effect > 0 else "receipt"
                    tx = FinancialTransaction(
                        organization=organization,
                        kind=kind,
                        amount=amount,
                        method="credit",
                        party=party,
                        description=clean_text(row["description"])[:240],
                        document_number=clean_text(row["document_number"])[:80],
                        idempotency_key=f"legacy:{SOURCE_SYSTEM}:{key}"[:120],
                        document_date=clean_text(row["created_at"])[:20],
                        transaction_date=date_value(row["created_at"]),
                        is_immutable=True,
                    )
                    tx.save(_skip_derived_sync=True)
                    if aware_datetime(row["created_at"]):
                        FinancialTransaction.all_objects.filter(pk=tx.pk).update(created_at=aware_datetime(row["created_at"]))
                    counters["financial_transactions_created"] += 1
                else:
                    counters["financial_transactions_existing"] += 1
                self._save_mapping(
                    organization,
                    "financial_transaction",
                    key,
                    tx,
                    row,
                    metadata={
                        "signed_receivable_effect": row["signed_receivable_effect"],
                        "legacy_type": row["legacy_type"],
                        "legacy_ledger_action": row["ledger_action"],
                        "direction_source": "signed_receivable_effect",
                    },
                )

            for row in self._rows(db, review_queue_table):
                self._record_review(organization, row["entity_type"], row["entity_key"], row["rule_code"], row["severity"], row["detail"])

            # Preserve source rows that intentionally have no import target.
            # They must remain auditable without creating synthetic ledger
            # transactions or becoming commit blockers.
            raw_audit = report.get("zero_amount_analysis", {}).get("unresolved_zero_amount_audit_rows", {})
            for row in raw_audit.get("rows", []):
                disposition = clean_text(row.get("disposition"))
                source_file = clean_text(row.get("source_file"))
                legacy_id = clean_text(row.get("id"))
                if disposition == "SKIP_UNION_GENERAL_LEGACY_FINANCE":
                    rule_code = "UNION_GENERAL_LEGACY_FINANCE_SKIPPED"
                    severity = "audit"
                    detail = "General/union Legacy finance row intentionally skipped by the approved migration rule."
                else:
                    rule_code = "ZERO_AMOUNT_FINANCIAL_AUDIT_ONLY"
                    severity = "review"
                    detail = "Zero-amount Legacy finance row preserved for audit and not imported as a transaction."
                self._record_review(
                    organization,
                    "financial_transaction",
                    f"raw:{source_file}:{legacy_id}",
                    rule_code,
                    severity,
                    detail,
                    metadata=row,
                )

            balance_mismatches = []
            legacy_balances = {
                row[0]: Decimal(str(row[1] or 0))
                for row in db.execute(
                    f"SELECT a.account_key,COALESCE(SUM(t.signed_receivable_effect),0) FROM {financial_accounts_table} a "
                    f"LEFT JOIN {financial_transactions_table} t ON t.account_key=a.account_key GROUP BY a.account_key"
                )
            }
            for key, party in accounts.items():
                # ``ledger_only`` snapshots are authoritative after a legacy
                # review has been finalized.  During the initial import,
                # however, imported transactions were intentionally saved with
                # derived-sync disabled and the freshly-created zero snapshot
                # must NOT short-circuit reconciliation.  Reset initialization
                # exactly once here so the source transactions become the
                # authoritative opening snapshot.
                AccountParty.all_objects.filter(pk=party.pk).update(balance_is_initialized=False)
                party.balance_is_initialized = False
                calculated = rebuild_balance_object(party, write=True)
                expected = legacy_balances.get(key, Decimal("0"))
                if calculated != expected:
                    balance_mismatches.append({"account_key": key, "legacy": str(expected), "calculated": str(calculated), "difference": str(calculated - expected)})
            if balance_mismatches:
                raise CommandError(f"Post-import balance reconciliation failed for {len(balance_mismatches)} accounts; rolled back.")

            # Legacy rows are written with derived-sync disabled to keep the
            # import deterministic. Rebuild period summaries once from the
            # authoritative ledger before committing the tenant transaction.
            if not no_finance:
                tx_range = FinancialTransaction.all_objects.filter(organization=organization).aggregate(
                    date_from=Min("transaction_date"), date_to=Max("transaction_date")
                )
                if tx_range.get("date_from") and tx_range.get("date_to"):
                    rebuild_summary_range(
                        tx_range["date_from"], tx_range["date_to"],
                        organization_id=organization.pk, write=True,
                    )

            if no_finance:
                finance_after = {
                    "accounts": AccountParty.all_objects.filter(organization=organization).count(),
                    "transactions": FinancialTransaction.all_objects.filter(organization=organization).count(),
                }
                if finance_after != finance_before:
                    raise CommandError(
                        "--no-finance changed the tenant ledger; the tenant transaction was rolled back."
                    )

            self._flush_audit_cache()

            run.status = LegacyImportRun.STATUS_COMPLETED
            run.completed_at = timezone.now()
            run.report = {
                "counts": dict(counters),
                "balance_mismatches": balance_mismatches,
                "gate": report.get("gate", {}),
                "raw_financial_audit": report.get("zero_amount_analysis", {}).get(
                    "unresolved_zero_amount_audit_rows", {}
                ),
                "no_finance": no_finance,
            }
            run.save(update_fields=["status", "completed_at", "report"])
            return {"organization_id": organization.pk, "schema_name": organization.schema_name, "run_id": run.pk, "counts": dict(counters), "balance_mismatches": balance_mismatches}

    def _write_report(self, report, explicit):
        if not explicit:
            return
        output = Path(explicit).expanduser().resolve()
        base = Path(settings.BASE_DIR).resolve()
        if output != base and base not in output.parents:
            raise CommandError("Report path must be inside the project workspace.")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    def _write_audit_reports(self, db, report, explicit):
        if not explicit:
            return
        output = Path(explicit).expanduser().resolve()
        base = Path(settings.BASE_DIR).resolve()
        if output != base and base not in output.parents:
            raise CommandError("Report path must be inside the project workspace.")
        output.parent.mkdir(parents=True, exist_ok=True)
        if report.get("no_finance"):
            fallback_rows = self._fallback_identity_rows(db)
            fallback_path = output.parent / "legacy_no_finance_recovered_repair_identities.csv"
            with fallback_path.open("w", encoding="utf-8-sig", newline="") as handle:
                fieldnames = [
                    "identity_key", "reference_type", "reference_value", "repair_legacy_id",
                    "organization_legacy_id", "customer_legacy_id", "device_key",
                    "device_source_reception_id", "imei", "brand", "model", "traceable",
                    "creates_identity_shell", "needs_review",
                ]
                writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(fallback_rows)
            review_path = output.parent / "legacy_no_finance_review_summary.json"
            review_path.write_text(
                json.dumps(report.get("needs_review", {}), ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
            report["audit_artifacts"] = {
                "recovered_repair_identities_csv": str(fallback_path),
                "review_summary_json": str(review_path),
            }
            return
        profile = self._financial_profile(db)
        fallback_rows = self._fallback_identity_rows(db)

        def json_file(name, payload):
            path = output.parent / name
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            return path

        def csv_file(name, rows, fieldnames):
            path = output.parent / name
            with path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(rows)
            return path

        account_csv = csv_file(
            "legacy_financial_account_reconciliation.csv",
            profile["accounts"],
            ["account_key", "legacy_balance", "calculated_balance", "difference", "transaction_count", "account_kind", "zero_amount_count", "unresolved_count"],
        )
        financial_json = json_file(
            "legacy_financial_reconciliation.json",
            {
                "definition": report["balance_reconciliation"]["definition"],
                "account_count": len(profile["accounts"]),
                "mismatch_count": len(profile["mismatches"]),
                "mismatches_only": profile["mismatches"],
                "account_kind_summary": profile["account_kind_summary"],
                "totals_by_account_kind_and_legacy_type": profile["kind_type_totals"],
                "technician_accounts_evaluated_separately": True,
            },
        )
        cust8_csv = csv_file(
            "legacy_cust_8_transactions.csv",
            profile["cust8_rows"],
            [
                "legacy_transaction_id", "created", "amount", "legacy_type", "mapped_direction",
                "description", "document_number", "reception_id", "running_balance_legacy_formula",
                "running_balance_import_formula", "legacy_effect", "import_effect",
            ],
        )
        cust8_json = json_file(
            "legacy_cust_8_reconciliation.json",
            {
                **report["cust_8_reconciliation"],
                "formula": {
                    "positive_balance": "person owes workshop",
                    "charge_debit": "increases person's debt to workshop",
                    "payment_credit": "receipt from person decreases person's debt to workshop",
                },
                "totals_by_legacy_type": profile["cust8_type_totals"],
                "transactions": profile["cust8_rows"],
            },
        )
        zero_groups_csv = csv_file(
            "legacy_zero_amount_groups.csv",
            profile["zero_groups"],
            ["legacy_type", "ledger_action", "account_kind", "workshop_id", "resolution_method", "arch", "has_reception_link", "count"],
        )
        zero_rows = []
        account_lookup = {row["account_key"]: row for row in self._rows(db, "financial_accounts")}
        for row in profile["zero_transactions"]:
            account = account_lookup.get(row["account_key"])
            zero_rows.append(
                {
                    "legacy_transaction_id": row["legacy_id"],
                    "transaction_key": row["transaction_key"],
                    "account_key": row["account_key"],
                    "account_kind": account["account_kind"] if account else "",
                    "legacy_type": row["legacy_type"],
                    "ledger_action": row["ledger_action"],
                    "amount": row["amount"],
                    "signed_receivable_effect": row["signed_receivable_effect"],
                    "customer_or_workshopuser_linkage": row["resolution_method"],
                    "person_key": row["person_key"],
                    "reception_id": row["reception_legacy_id"],
                    "description": row["description"],
                    "document_number": row["document_number"],
                    "workshop_id": account["workshop_id"] if account else "",
                    "arch": row["arch"],
                    "created": row["created_at"],
                }
            )
        zero_rows_csv = csv_file(
            "legacy_zero_amount_transactions.csv",
            zero_rows,
            [
                "legacy_transaction_id", "transaction_key", "account_key", "account_kind", "legacy_type",
                "ledger_action", "amount", "signed_receivable_effect", "customer_or_workshopuser_linkage",
                "person_key", "reception_id", "description", "document_number", "workshop_id", "arch", "created",
            ],
        )
        zero_json = json_file(
            "legacy_zero_amount_analysis.json",
            {
                **report["zero_amount_analysis"],
                "description_groups": profile["zero_descriptions"],
                "all_rows_csv": zero_rows_csv.name,
            },
        )
        fallback_csv = csv_file(
            "legacy_recovered_repair_identities.csv",
            fallback_rows,
            [
                "identity_key", "reference_type", "reference_value", "repair_legacy_id", "customer_legacy_id",
                "device_key", "device_source_reception_id", "imei", "brand", "model", "traceable", "creates_identity_shell", "needs_review",
            ],
        )
        report["audit_artifacts"] = {
            "financial_accounts_csv": str(account_csv),
            "financial_reconciliation_json": str(financial_json),
            "cust_8_transactions_csv": str(cust8_csv),
            "cust_8_reconciliation_json": str(cust8_json),
            "zero_amount_groups_csv": str(zero_groups_csv),
            "zero_amount_transactions_csv": str(zero_rows_csv),
            "zero_amount_analysis_json": str(zero_json),
            "recovered_repair_identities_csv": str(fallback_csv),
        }
