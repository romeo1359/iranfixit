from __future__ import annotations

from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from repairs.models import TheftReportPayment
from saas.models import Organization
from saas.services import public_schema_context, tenant_schema_context


class _RequestProxy(SimpleNamespace):
    def build_absolute_uri(self, path="/"):
        base = (getattr(settings, "PUBLIC_SITE_URL", "") or "").strip().rstrip("/")
        return f"{base}/{str(path).lstrip('/')}" if base else str(path)


class Command(BaseCommand):
    help = "Finalize a PSP-verified theft payment that could not create its report."

    def add_arguments(self, parser):
        parser.add_argument("--public-id", required=True)
        parser.add_argument("--organization-id", type=int)
        parser.add_argument("--skip-notify", action="store_true")

    def handle(self, *args, **options):
        public_id = options["public_id"].strip()
        requested_org_id = options.get("organization_id")
        with public_schema_context():
            organizations = list(
                Organization.objects.filter(status__in=["trial", "active", "suspended"])
                .only("id", "name", "schema_name")
                .order_by("id")
            )
        if requested_org_id:
            organizations = [org for org in organizations if org.id == requested_org_id]
        if not organizations:
            raise CommandError("No eligible organization/schema found.")

        found = []
        for organization in organizations:
            try:
                with tenant_schema_context(organization.schema_name):
                    payment = TheftReportPayment.all_objects.select_related("report").filter(public_id=public_id).first()
                    if payment:
                        found.append((organization, payment.pk))
            except Exception as exc:
                self.stderr.write(f"Skipped {organization.schema_name}: {exc}")
        if not found:
            raise CommandError("Theft payment was not found in tenant schemas.")
        if len(found) > 1:
            raise CommandError("The same public id exists in more than one schema; pass --organization-id.")

        organization, payment_pk = found[0]
        request = _RequestProxy(user=AnonymousUser(), organization=organization, META={})
        with tenant_schema_context(organization.schema_name):
            from repairs.views import _create_theft_report_from_payload, _safe_theft_completion_notifications

            payment = TheftReportPayment.all_objects.select_related("report").get(pk=payment_pk)
            if payment.status == "paid" and payment.report_id:
                report = payment.report
            else:
                if not payment.verified_at or not (payment.reference_id or payment.sale_reference_id):
                    raise CommandError("Payment has no stored PSP verification evidence; do not force-finalize it.")
                with transaction.atomic():
                    locked = TheftReportPayment.all_objects.select_for_update().get(pk=payment.pk)
                    report, _created = _create_theft_report_from_payload(request, locked.get_form_payload(), payment=locked)
                    locked.status = "paid"
                    locked.report = report
                    locked.failure_message = ""
                    locked.reconciliation_required = False
                    locked.paid_at = locked.paid_at or locked.verified_at or timezone.now()
                    locked.save(update_fields=[
                        "status", "report", "failure_message", "reconciliation_required", "paid_at", "updated_at"
                    ])
                    payment = locked
            if not options["skip_notify"]:
                _safe_theft_completion_notifications(request, report, payment=payment)

        self.stdout.write(self.style.SUCCESS(
            f"Reconciled payment {public_id}; tracking code={report.tracking_code}; schema={organization.schema_name}"
        ))
