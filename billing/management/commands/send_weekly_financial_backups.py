from __future__ import annotations

from datetime import datetime, timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.mail import EmailMessage
from django.core.management.base import BaseCommand
from django.utils import timezone

from billing.financial_backup import build_financial_backup_xlsx
from repairs.models import WorkshopProfile
from saas.models import Organization
from saas.services import active_module_codes_for, operational_schema_for_organization, public_schema_context, tenant_schema_context
from saas.context import reset_current_organization_id, set_current_organization_id
from django.core.exceptions import ValidationError
from django.core.validators import validate_email


class Command(BaseCommand):
    help = "Email one tenant-isolated financial backup to every workshop each week."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=1000)
        parser.add_argument("--force", action="store_true")
        parser.add_argument("--schema", default="")
        parser.add_argument("--dry-run", action="store_true", help="Build and validate workbooks without sending email or marking them sent.")

    def handle(self, *args, **options):
        if not settings.FINANCIAL_BACKUP_EMAIL_ENABLED and not options["force"] and not options["dry_run"]:
            self.stdout.write("Financial backup email is disabled; configure SMTP first.")
            return
        if not options["force"] and not options["dry_run"] and not cache.add("ifx:weekly-financial-backup-run", "1", timeout=3600):
            return
        with public_schema_context():
            tenants = list(
                Organization.objects.select_related("owner").filter(
                    organization_type=Organization.TYPE_WORKSHOP,
                    status__in=["trial", "active"],
                ).exclude(schema_name="").order_by("id")[:max(1, options["limit"])]
            )
        if options["schema"]:
            tenants = [row for row in tenants if row.schema_name == options["schema"]]
        sent = skipped = failed = dry_run_count = 0
        for tenant in tenants:
            try:
                result = self._send_tenant(tenant, force=options["force"], dry_run=options["dry_run"])
                if result == "sent":
                    sent += 1
                elif result == "dry-run":
                    dry_run_count += 1
                else:
                    skipped += 1
            except Exception as exc:
                failed += 1
                self.stderr.write(f"{tenant.schema_name}: {exc}")
        self.stdout.write(self.style.SUCCESS(f"financial backups: sent={sent} dry_run={dry_run_count} skipped={skipped} failed={failed}"))

    def _send_tenant(self, tenant, *, force=False, dry_run=False):
        metadata = dict(tenant.metadata or {})
        if not force and "accounting" not in set(active_module_codes_for(tenant)):
            return "accounting-module-inactive"
        if not force and not metadata.get("financial_backup_enabled"):
            return "disabled-by-workshop"
        last_raw = metadata.get("weekly_financial_backup_last_sent_at") or ""
        try:
            last_sent = datetime.fromisoformat(last_raw)
            if timezone.is_naive(last_sent):
                last_sent = timezone.make_aware(last_sent)
        except (TypeError, ValueError):
            last_sent = None
        if not force and not dry_run and last_sent and timezone.now() < last_sent + timedelta(days=7):
            return "recent"

        operational_schema = operational_schema_for_organization(tenant)
        token = set_current_organization_id(tenant.id)
        try:
            with tenant_schema_context(operational_schema):
                WorkshopProfile.current()  # ensure the tenant's operational profile is available
                recipient = (metadata.get("financial_backup_email") or "").strip()
                if not recipient and not dry_run:
                    return "no-email"
                if recipient:
                    try:
                        validate_email(recipient)
                    except ValidationError:
                        return "invalid-email"
                payload = build_financial_backup_xlsx()
        finally:
            reset_current_organization_id(token)
        if dry_run:
            payload.seek(0)
            signature = payload.read(4)
            payload.close()
            if signature != b"PK\x03\x04":
                raise RuntimeError("Generated financial backup is not a valid XLSX container")
            return "dry-run"
        stamp = timezone.localdate().isoformat()
        message = EmailMessage(
            subject=f"نسخه پشتیبان مالی هفتگی {tenant.name} - {stamp}",
            body=(f"مدیریت محترم {tenant.name}\n\nنسخه پشتیبان اطلاعات مالی تعمیرگاه تا تاریخ {stamp} پیوست شده است. "
                  "این فایل را در محل امن نگهداری کنید.\n\nایران فیکسیت"),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[recipient],
        )
        payload.seek(0)
        message.attach(
            f"iranfixit-financial-{tenant.slug}-{stamp}.xlsx",
            payload.read(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        payload.close()
        if message.send(fail_silently=False) != 1:
            raise RuntimeError("Email backend did not accept the message")
        with public_schema_context():
            current = Organization.objects.get(pk=tenant.pk)
            current_metadata = dict(current.metadata or {})
            current_metadata["weekly_financial_backup_last_sent_at"] = timezone.now().isoformat()
            current.metadata = current_metadata
            current.save(update_fields=["metadata", "updated_at"])
        return "sent"
