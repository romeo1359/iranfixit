from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand
from django.urls import reverse
from django.utils import timezone

from repairs.models import OnlineRepairOffer, SmsProviderSetting
from repairs.sms_service import send_sms


class Command(BaseCommand):
    help = "Retry only workshop offers whose customer-SMS checkbox was selected; never sends automatic bulk offer alerts."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        provider = SmsProviderSetting.current()
        offers = (
            OnlineRepairOffer.objects.select_related("lead", "workshop")
            .filter(
                customer_sms_requested=True,
                customer_sms_sent_at__isnull=True,
                customer_sms_message_id="",
                status__in=["submitted", "accepted"],
                lead__status__in=["proposal_open", "priced", "customer_notified", "matched"],
            )
            .order_by("created_at")[: max(1, options["limit"])]
        )
        sent = failed = skipped = 0
        for offer in offers:
            lead = offer.lead
            if not lead.is_offer_window_open:
                offer.status = "expired"
                offer.save(update_fields=["status", "updated_at"])
                skipped += 1
                continue
            base = (getattr(settings, "PUBLIC_SITE_URL", "") or ("https://" + getattr(settings, "PUBLIC_DOMAIN", ""))).rstrip("/")
            tracking_url = base + reverse("online_repair_tracking", kwargs={"tracking_code": lead.tracking_code})
            text = (
                f"{lead.customer_name} عزیز؛ {offer.workshop.name} برای تعمیر "
                f"{lead.device_brand} {lead.device_model} پیشنهاد {offer.display_price} ثبت کرد. "
                f"مشاهده پیشنهادها: {tracking_url}"
            )
            result = send_sms(
                provider, lead.phone, text, refresh_balance=True,
                organization=offer.workshop, charge_wallet=True,
            )
            offer.customer_sms_message_id = result.message_id or ""
            offer.customer_sms_cost_toman = result.provider_cost_toman or result.charged_amount_toman or Decimal("0")
            offer.customer_sms_error = "" if result.success else (result.error or "ارسال پیامک ناموفق بود")[:500]
            offer.customer_sms_sent_at = timezone.now() if result.success else None
            offer.notified_at = offer.customer_sms_sent_at
            offer.save(update_fields=[
                "customer_sms_message_id", "customer_sms_cost_toman", "customer_sms_error",
                "customer_sms_sent_at", "notified_at", "updated_at",
            ])
            if result.success:
                sent += 1
            else:
                failed += 1
        self.stdout.write(self.style.SUCCESS(f"optional offer sms sent={sent} failed={failed} skipped={skipped}"))
