from collections import defaultdict

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from customers.models import Customer
from technicians.models import Technician
from repairs.models import PartSeller, PersonProfile
from repairs.person_location import best_existing_location, canonical_person_location, sync_person_location
from saas.models import Organization
from saas.services import operational_schema_for_organization, public_schema_context, tenant_schema_context


class Command(BaseCommand):
    help = (
        "Audit/synchronize province, city, address and coordinates for duplicate person "
        "identities (Customer, PersonProfile, Technician, PartSeller) inside one organization."
    )

    def add_arguments(self, parser):
        parser.add_argument("--organization-id", type=int, required=True)
        parser.add_argument("--phone", default="", help="Optional single normalized phone to inspect/repair.")
        parser.add_argument("--apply", action="store_true", help="Persist changes. Default is dry-run.")

    def handle(self, *args, **options):
        organization_id = options["organization_id"]
        requested_phone = (options.get("phone") or "").strip()
        with public_schema_context():
            organization = Organization.objects.filter(pk=organization_id).first()
            if not organization:
                raise CommandError(f"Organization {organization_id} does not exist.")
            schema_candidates = [organization.schema_name, operational_schema_for_organization(organization)]
        schemas = list(dict.fromkeys(schema for schema in schema_candidates if schema)) or [""]

        total_groups = changed_groups = skipped_groups = conflict_groups = 0
        for schema_name in schemas:
            context = tenant_schema_context(schema_name) if schema_name else public_schema_context()
            with context:
                grouped = defaultdict(list)
                querysets = [
                    Customer.all_objects.filter(organization_id=organization_id).exclude(phone=""),
                    PersonProfile.all_objects.filter(organization_id=organization_id).exclude(phone=""),
                    Technician.all_objects.filter(organization_id=organization_id).exclude(phone=""),
                    PartSeller.objects.filter(organization_id=organization_id).exclude(phone=""),
                ]
                if requested_phone:
                    querysets = [qs.filter(phone=requested_phone) for qs in querysets]
                for queryset in querysets:
                    for row in queryset.only("id", "phone", "province", "city", "address", "latitude", "longitude"):
                        grouped[(row.phone or "").strip()].append(row)

                self.stdout.write(f"schema={schema_name or 'current'} identity_groups={len(grouped)}")
                for phone, rows in sorted(grouped.items()):
                    if not phone:
                        continue
                    total_groups += 1
                    source = best_existing_location(rows)
                    if not source:
                        continue
                    signatures = {
                        (
                            (getattr(row, "province", "") or "").strip(),
                            (getattr(row, "city", "") or "").strip(),
                            (getattr(row, "address", "") or "").strip(),
                            str(getattr(row, "latitude", None) or ""),
                            str(getattr(row, "longitude", None) or ""),
                        )
                        for row in rows
                    }
                    if len(signatures) > 1:
                        conflict_groups += 1
                    try:
                        location = canonical_person_location(**source)
                    except ValidationError as exc:
                        skipped_groups += 1
                        self.stderr.write(
                            self.style.WARNING(f"phone={phone} skipped invalid location: {'; '.join(exc.messages)}")
                        )
                        continue
                    canonical_signature = (
                        location["province"], location["city"], location["address"],
                        str(location["latitude"] or ""), str(location["longitude"] or ""),
                    )
                    needs_change = len(signatures) > 1 or any(signature != canonical_signature for signature in signatures)
                    if not needs_change:
                        continue
                    changed_groups += 1
                    self.stdout.write(
                        f"phone={phone} rows={len(rows)} -> province={location['province'] or '-'} "
                        f"city={location['city'] or '-'} address={location['address'] or '-'} "
                        f"lat={location['latitude'] or '-'} lng={location['longitude'] or '-'}"
                    )
                    if options["apply"]:
                        sync_person_location(phone, location, organization_id=organization_id)

        summary = (
            f"groups={total_groups} differing={changed_groups} conflicts={conflict_groups} "
            f"skipped_invalid={skipped_groups} mode={'APPLY' if options['apply'] else 'DRY-RUN'}"
        )
        if requested_phone and total_groups == 0:
            raise CommandError(f"No identity rows found for phone={requested_phone}.")
        self.stdout.write(self.style.SUCCESS(summary) if options["apply"] else self.style.WARNING(summary))
