from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from devices.models import ImeiReport
from repairs.models import SmsProviderSetting
from repairs.sms_service import send_sms
from saas.context import reset_current_organization_id, set_current_organization_id
from saas.models import Organization, TheftReportSetting
from saas.services import operational_schema_for_organization, public_schema_context


class Command(BaseCommand):
    help = "Send idempotent SMS reminders before theft alert expiration."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        with public_schema_context():
            setting = TheftReportSetting.current()
            enabled = setting.renewal_sms_enabled
            reminder_days = setting.renewal_reminder_days_before
            renewal_months = setting.renewal_months
            renewal_price = int(setting.renewal_price_toman)
            tenants = list(Organization.objects.filter(status__in=["trial", "active", "suspended"]).exclude(schema_name=""))
        if not enabled:
            self.stdout.write("Theft renewal reminder SMS is disabled.")
            return
        sent = 0
        now = timezone.now()
        until = now + timedelta(days=reminder_days)
        for tenant in tenants:
            token = set_current_organization_id(tenant.id)
            try:
                try:
                    from django_tenants.utils import schema_context
                    context = schema_context(operational_schema_for_organization(tenant))
                except ImportError:
                    from contextlib import nullcontext
                    context = nullcontext()
                with context:
                    rows = ImeiReport.objects.filter(
                        report_type=ImeiReport.THEFT, approval_status="approved", is_active=True,
                        valid_until__gt=now, valid_until__lte=until, renewal_reminder_sent_at__isnull=True,
                    ).order_by("valid_until")[: max(options["limit"] - sent, 0)]
                    provider = SmsProviderSetting.current()
                    for report in rows:
                        link = f"/theft-report/track/{report.tracking_code}/"
                        body = f"{report.reporter_name} عزیز؛ اعتبار هشدار IMEI شما رو به پایان است. تمدید {renewal_months} ماهه: {renewal_price:,} تومان. {link}"
                        result = send_sms(provider, report.reporter_phone, body)
                        if getattr(result, "success", False):
                            report.renewal_reminder_sent_at = timezone.now()
                            report.save(update_fields=["renewal_reminder_sent_at"])
                            sent += 1
                        if sent >= options["limit"]:
                            break
            finally:
                reset_current_organization_id(token)
            if sent >= options["limit"]:
                break
        self.stdout.write(self.style.SUCCESS(f"sent={sent}"))
