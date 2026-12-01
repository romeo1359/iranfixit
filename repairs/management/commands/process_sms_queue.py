from __future__ import annotations

import logging

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection
from django.db.utils import DatabaseError
from django.utils import timezone

from repairs.sms_service import send_sms
from repairs.sms_worker_schemas import schemas_with_pending_rows, sms_capable_schemas
from saas.models import Organization

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Process queued SMS notifications per tenant schema."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=50, help="Maximum queued messages per tenant.")
        parser.add_argument("--schema", help="Process a single tenant schema_name.")
        parser.add_argument("--dry-run", action="store_true", help="Show work without sending SMS.")

    def handle(self, *args, **options):
        limit = max(1, int(options["limit"]))
        schema = (options.get("schema") or "").strip()
        tenants = Organization.objects.filter(status__in=["trial", "active"]).exclude(schema_name="")
        if schema:
            tenants = tenants.filter(schema_name=schema)

        organizations = list(tenants.order_by("id"))
        organizations_by_schema = {item.schema_name: item for item in organizations}
        if connection.vendor == "postgresql":
            capable = set(sms_capable_schemas())
            selected_schemas = [item for item in organizations_by_schema if item in capable]
            selected_schemas = schemas_with_pending_rows(selected_schemas)
        else:
            capable = set(organizations_by_schema)
            selected_schemas = list(organizations_by_schema)[:1]

        total_sent = 0
        total_failed = 0
        total_skipped = len(organizations) - len(organizations_by_schema.keys() & capable)
        for schema_name in selected_schemas:
            tenant = organizations_by_schema[schema_name]
            try:
                sent, failed = self._process_tenant(
                    tenant,
                    limit=limit,
                    dry_run=options["dry_run"],
                )
            except DatabaseError as exc:
                # A number of imported Legacy organizations intentionally have
                # no operational tables yet.  One incomplete workspace must not
                # terminate the platform-wide worker or flood its logs with a
                # traceback on every scheduler pass.
                total_skipped += 1
                logger.info(
                    "SMS queue skipped unavailable tenant schema: tenant=%s schema=%s error=%s",
                    tenant.pk,
                    tenant.schema_name,
                    str(exc).splitlines()[0][:180],
                )
                connection.close_if_unusable_or_obsolete()
                continue
            total_sent += sent
            total_failed += failed

        self.stdout.write(
            self.style.SUCCESS(
                f"SMS queue processed. sent={total_sent} failed={total_failed} skipped={total_skipped}"
            )
        )

    def _process_tenant(self, tenant, *, limit, dry_run):
        if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.vendor == "postgresql":
            from django_tenants.utils import schema_context

            with schema_context(tenant.schema_name):
                return self._process_current_schema(tenant, limit=limit, dry_run=dry_run)
        return self._process_current_schema(tenant, limit=limit, dry_run=dry_run)

    def _process_current_schema(self, tenant, *, limit, dry_run):
        from datetime import timedelta
        from repairs.models import RepairNotification, SmsProviderSetting

        provider = SmsProviderSetting.current()
        now = timezone.now()
        manual_only_note = "مهلت ارسال خودکار ۲۴ ساعته پایان یافت؛ این پیام فقط دستی قابل ارسال است."
        pending = RepairNotification.all_objects.filter(
            channel="sms", delivery_status="queued", is_sent=False,
        )
        # PostgreSQL physically isolates each tenant schema. SQLite does not;
        # do not process another workshop's outbox under this tenant's run.
        if connection.vendor != "postgresql":
            pending = pending.filter(organization_id=tenant.pk)
        expired = pending.filter(created_at__lt=now - timedelta(hours=24))
        if not dry_run:
            expired.update(
                delivery_status="failed", failed_at=now,
                manual_note=manual_only_note,
                error_message="AUTO_SEND_WINDOW_EXPIRED",
            )
        # Import markers describe historical rows, not a new customer event.
        # Never let a replay/imported receipt enter the automatic sender again.
        legacy_queued = pending.filter(
            repair__problem__icontains="legacy:",
        ).exclude(template_code__in=["custom", "custom_sms"])
        if not dry_run:
            legacy_queued.update(
                delivery_status="failed", failed_at=now,
                manual_note="پیام تاریخی مهاجرت داده شد؛ فقط ارسال دستی مجاز است.",
                error_message="LEGACY_IMPORT_AUTO_SEND_BLOCKED",
            )
        queued = list(pending.order_by("created_at", "id").values_list("id", "recipient")[:limit])
        sent = failed = 0
        if provider.provider == "manual":
            # A worker cannot truthfully mark a human-only delivery as sent.
            # Keep the item open for the operator's explicit action in the SMS
            # outbox, including for a receipt selected as "SMS only".
            if not dry_run:
                pending.exclude(manual_note="نیازمند ارسال دستی؛ پردازشگر پیامکی ارسال نکرده است.").update(
                    manual_note="نیازمند ارسال دستی؛ پردازشگر پیامکی ارسال نکرده است."
                )
            return sent, failed

        for notification_id, recipient in queued:
            if dry_run:
                self.stdout.write(f"[dry-run] {tenant.schema_name} notification={notification_id} recipient={recipient}")
                continue

            # A conditional UPDATE is an atomic, durable claim on PostgreSQL
            # and SQLite. A second worker seeing the same candidate gets zero
            # updated rows, so it cannot call the provider a second time. Do
            # not hold a database transaction open across the network request.
            claimed = pending.filter(pk=notification_id).update(
                delivery_status="submitted",
                manual_note="در حال ارسال؛ در صورت توقف پردازشگر، نتیجه باید دستی بررسی شود.",
                error_message="SMS_SEND_IN_PROGRESS",
            )
            if not claimed:
                continue

            notification = RepairNotification.all_objects.select_related("repair").filter(pk=notification_id).first()
            if notification is None:
                continue

            try:
                result = send_sms(
                    provider,
                    notification.recipient,
                    notification.message,
                    # Do not wait for a second provider API call before the
                    # accepted send is persisted and the tenant is charged.
                    refresh_balance=False,
                    pattern_code=notification.pattern_code if notification.send_mode == "pattern" else "",
                    pattern_params=notification.pattern_params if notification.send_mode == "pattern" else None,
                    organization=getattr(notification.repair, "organization", None) or tenant,
                    charge_wallet=False,
                )
            except Exception as exc:
                # A timeout/exception may occur *after* the provider accepted
                # the SMS. Never put this row back in the automatic queue.
                notification.manual_note = "نتیجه ارسال نامشخص است؛ پیش از ارسال مجدد با سرویس‌دهنده بررسی شود."
                notification.error_message = "SMS_SEND_OUTCOME_UNKNOWN"
                notification.save(update_fields=["manual_note", "error_message"])
                failed += 1
                logger.warning(
                    "SMS send outcome unknown: notification=%s error_type=%s",
                    notification.pk, type(exc).__name__,
                )
                continue
            if result.success:
                notification.delivery_status = "sent" if result.dry_run else "submitted"
                notification.is_sent = bool(result.dry_run)
                notification.sent_at = timezone.now()
                notification.failed_at = None
                notification.provider_message_id = result.message_id[:120]
                notification.provider_cost_toman = result.provider_cost_toman
                notification.provider_balance_before = result.balance_before
                notification.provider_balance_after = result.balance
                notification.provider_balance_unit = result.balance_unit
                notification.provider_status_checked_at = timezone.now() if result.dry_run else None
                notification.manual_note = "ارسال تست؛ پیامک واقعی ارسال نشد." if result.dry_run else "در انتظار بررسی وضعیت سرویس‌دهنده پس از ۳۰ ثانیه"
                notification.error_message = ""
                notification.save(update_fields=[
                    "delivery_status", "is_sent", "sent_at", "failed_at",
                    "provider_message_id", "provider_cost_toman",
                    "provider_balance_before", "provider_balance_after",
                    "provider_balance_unit", "provider_status_checked_at",
                    "manual_note", "error_message",
                ])
                if not result.dry_run:
                    from repairs.sms_reconciliation import charge_accepted_notification
                    charge_accepted_notification(notification)
                sent += 1
            else:
                notification.delivery_status = "failed"
                notification.is_sent = False
                notification.failed_at = timezone.now()
                notification.error_message = result.error[:300]
                notification.save(update_fields=["delivery_status", "is_sent", "failed_at", "error_message"])
                failed += 1
                logger.warning("SMS queue item failed: notification=%s error=%s", notification.pk, notification.error_message)
        return sent, failed
