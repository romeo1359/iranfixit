from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from billing.models import PaymentGatewaySetting, PaymentTransaction, PersonalPaymentTransaction
from repairs.models import TheftReportPayment
from saas.models import Organization
from saas.services import operational_schema_for_organization, public_schema_context, tenant_schema_context


COPY_FIELDS = (
    "gateway",
    "is_active",
    "is_default",
    "sandbox",
    "merchant_id",
    "terminal_id",
    "username",
    "password_encrypted",
    "api_key_encrypted",
    "request_url",
    "payment_url",
    "verify_url",
    "timeout_seconds",
    "description",
)


class Command(BaseCommand):
    help = "Move tenant-owned payment settings accidentally saved in the shared/default schema."

    def add_arguments(self, parser):
        parser.add_argument("--commit", action="store_true", help="Apply changes; default is dry-run.")
        parser.add_argument("--organization-id", type=int)

    def handle(self, *args, **options):
        with public_schema_context():
            default = Organization.objects.filter(is_default=True).first()
            organizations = {
                row.pk: row
                for row in Organization.objects.exclude(schema_name="")
            }
        if not default:
            raise CommandError("Default organization/schema was not found.")

        with tenant_schema_context(default.schema_name):
            queryset = PaymentGatewaySetting.all_objects.filter(organization__isnull=False)
            if options.get("organization_id"):
                queryset = queryset.filter(organization_id=options["organization_id"])
            source_rows = [
                {
                    "id": row.pk,
                    "organization_id": row.organization_id,
                    **{field: getattr(row, field) for field in COPY_FIELDS},
                    "configured": row.is_configured,
                }
                for row in queryset.order_by("organization_id", "gateway")
            ]

        report = []
        for row in source_rows:
            organization = organizations.get(row["organization_id"])
            if not organization:
                raise CommandError(f"Gateway #{row['id']} references a missing organization.")
            target_schema = operational_schema_for_organization(organization)
            if not target_schema or target_schema == default.schema_name:
                report.append(
                    {
                        "organization_id": organization.pk,
                        "gateway": row["gateway"],
                        "source_schema": default.schema_name,
                        "target_schema": target_schema or "",
                        "action": "already_in_operational_schema",
                    }
                )
                continue
            item = {
                "organization_id": organization.pk,
                "organization": organization.name,
                "gateway": row["gateway"],
                "configured": row["configured"],
                "source_schema": default.schema_name,
                "target_schema": target_schema,
                "action": "would_copy" if not options["commit"] else "copied",
            }
            if options["commit"]:
                defaults = {field: row[field] for field in COPY_FIELDS if field != "gateway"}
                with tenant_schema_context(target_schema), transaction.atomic():
                    target, _created = PaymentGatewaySetting.all_objects.update_or_create(
                        organization_id=organization.pk,
                        gateway=row["gateway"],
                        defaults=defaults,
                    )
                    target.full_clean()
                with tenant_schema_context(default.schema_name), transaction.atomic():
                    source = PaymentGatewaySetting.all_objects.filter(pk=row["id"]).first()
                    if source:
                        protected = (
                            PaymentTransaction.all_objects.filter(gateway_setting=source).count()
                            + PersonalPaymentTransaction.all_objects.filter(gateway_setting=source).count()
                            + TheftReportPayment.all_objects.filter(gateway_setting=source).count()
                        )
                        if protected:
                            item["source_retained_references"] = protected
                        else:
                            source.delete()
                            item["source_deleted"] = True
            report.append(item)

        self.stdout.write(json.dumps({"mode": "commit" if options["commit"] else "dry-run", "gateways": report}, ensure_ascii=False, indent=2))
        if options["commit"]:
            self.stdout.write(self.style.SUCCESS("Tenant payment gateway locations were repaired."))
        else:
            self.stdout.write(self.style.WARNING("DRY-RUN only; rerun with --commit after reviewing the report."))
