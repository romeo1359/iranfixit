from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError

from billing.models import AccountParty
from billing.services.balances import rebuild_balance_object
from repairs.legacy_import_models import LegacyImportMapping
from saas.models import Organization
from saas.services import operational_schema_for_organization, public_schema_context, tenant_schema_context


class Command(BaseCommand):
    help = (
        "Recalculate imported Legacy AccountParty snapshots from their imported financial "
        "transactions exactly once. Safe dry-run by default; does not merge role ledgers."
    )

    def add_arguments(self, parser):
        parser.add_argument("--organization-id", type=int, required=True)
        parser.add_argument("--phone", default="")
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        organization_id = options["organization_id"]
        phone = (options.get("phone") or "").strip()
        with public_schema_context():
            organization = Organization.objects.filter(pk=organization_id).first()
            if not organization:
                raise CommandError(f"Organization {organization_id} does not exist.")
            schema_candidates = [organization.schema_name, operational_schema_for_organization(organization)]
        schemas = list(dict.fromkeys(schema for schema in schema_candidates if schema)) or [""]

        inspected = changed = missing = 0
        for schema_name in schemas:
            context = tenant_schema_context(schema_name) if schema_name else public_schema_context()
            with context:
                mappings = LegacyImportMapping.objects.filter(
                    organization_id=organization_id,
                    entity_type="financial_account",
                    target_app="billing",
                    target_model__iexact="accountparty",
                ).order_by("legacy_key", "id")
                target_ids = []
                mapping_by_pk = {}
                for mapping in mappings:
                    try:
                        pk = int(mapping.target_pk)
                    except (TypeError, ValueError):
                        continue
                    target_ids.append(pk)
                    mapping_by_pk[pk] = mapping
                parties = AccountParty.all_objects.filter(
                    organization_id=organization_id,
                    id__in=target_ids,
                    ledger_only=True,
                ).order_by("id")
                if phone:
                    parties = parties.filter(phone=phone)
                found_ids = set()
                for party in parties:
                    found_ids.add(party.pk)
                    inspected += 1
                    before = Decimal(party.current_balance or 0)
                    # The in-memory flag is enough to bypass the post-review
                    # ledger_only snapshot shortcut without mutating a dry-run.
                    party.balance_is_initialized = False
                    calculated = rebuild_balance_object(party, write=bool(options["apply"]))
                    mapping = mapping_by_pk.get(party.pk)
                    if calculated != before:
                        changed += 1
                    self.stdout.write(
                        f"schema={schema_name or 'current'} account={getattr(mapping, 'legacy_key', '-')} "
                        f"party={party.pk} name={party.name} phone={party.phone or '-'} "
                        f"kind={party.kind} before={before} ledger={calculated}"
                    )
                missing += len(set(target_ids) - found_ids)

        if phone and inspected == 0:
            raise CommandError(f"No mapped Legacy financial account found for phone={phone}.")
        summary = (
            f"inspected={inspected} changed={changed} missing_targets={missing} "
            f"mode={'APPLY' if options['apply'] else 'DRY-RUN'}"
        )
        self.stdout.write(self.style.SUCCESS(summary) if options["apply"] else self.style.WARNING(summary))
