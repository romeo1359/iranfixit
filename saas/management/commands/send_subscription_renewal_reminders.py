from __future__ import annotations

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from repairs.sms_service import send_sms
from repairs.models import SmsProviderSetting
from repairs.views import normalize_phone
from saas.models import AccountProfile, Organization, OrganizationModuleSubscription, Subscription, SubscriptionRenewalReminder
from saas.services import public_schema_context


class Command(BaseCommand):
    help = "Send one idempotent SMS reminder up to seven days before panel/module expiry."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=200)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        limit = max(1, min(int(options["limit"]), 2000))
        dry_run = bool(options["dry_run"])
        now = timezone.now()
        horizon = now + timedelta(days=7)
        candidates = []
        with public_schema_context():
            subscriptions = list(
                Subscription.objects.filter(
                    ends_at__gt=now,
                    ends_at__lte=horizon,
                    status__in=["trial", "active", "past_due"],
                    organization__status__in=["trial", "active"],
                ).select_related("organization", "organization__owner", "plan").order_by("ends_at", "id")[:limit]
            )
            remaining = max(0, limit - len(subscriptions))
            modules = list(
                OrganizationModuleSubscription.objects.filter(
                    ends_at__isnull=False,
                    ends_at__gt=now,
                    ends_at__lte=horizon,
                    status="active",
                    organization__status__in=["trial", "active"],
                ).select_related("organization", "organization__owner", "module").order_by("ends_at", "id")[:remaining]
            ) if remaining else []
            for row in subscriptions:
                candidates.append(("subscription", row, row.organization, row.plan.name))
            for row in modules:
                candidates.append(("module", row, row.organization, row.module.name))
            provider = SmsProviderSetting.current()

        sent = skipped = failed = 0
        for source_type, source, organization, label in candidates:
            owner = organization.owner
            with public_schema_context():
                profile = AccountProfile.objects.filter(user=owner).only("phone").first() if owner else None
            phone = normalize_phone((getattr(profile, "phone", "") or organization.phone or "").strip())
            expiry = source.ends_at
            days = max((timezone.localdate(expiry) - timezone.localdate()).days, 0)
            if source_type == "subscription":
                message = f"یادآوری ایران‌فیکسیت: اعتبار پنل {organization.name} ({label}) {days} روز دیگر پایان می‌یابد. برای جلوگیری از توقف امکانات و پیامک، اشتراک را تمدید کنید."
            else:
                message = f"یادآوری ایران‌فیکسیت: اعتبار ماژول «{label}» برای {organization.name} {days} روز دیگر پایان می‌یابد. در صورت نیاز از کاتالوگ امکانات تمدید کنید."
            fingerprint = f"renew:{source_type}:{source.pk}:{expiry.isoformat()}"
            with public_schema_context(), transaction.atomic():
                reminder, created = SubscriptionRenewalReminder.objects.get_or_create(
                    fingerprint=fingerprint,
                    defaults={
                        "organization": organization,
                        "owner": owner,
                        "source_type": source_type,
                        "source_id": str(source.pk),
                        "source_label": label,
                        "expires_at": expiry,
                        "phone": phone,
                        "message": message,
                    },
                )
                if not created or reminder.status in {"sent", "skipped"}:
                    continue
                if not phone:
                    reminder.status = "skipped"
                    reminder.error = "شماره موبایل مالک ثبت نشده است."
                    reminder.save(update_fields=["status", "error"])
                    skipped += 1
                    continue
                if dry_run:
                    reminder.status = "pending"
                    reminder.error = "dry-run"
                    reminder.save(update_fields=["status", "error"])
                    continue
            with public_schema_context():
                result = send_sms(provider, phone, message, organization=None, charge_wallet=False)
            with public_schema_context():
                reminder = SubscriptionRenewalReminder.objects.get(pk=reminder.pk)
                if result.success:
                    reminder.status = "sent"
                    reminder.provider_message_id = str(result.message_id or "")[:160]
                    reminder.sent_at = timezone.now()
                    reminder.error = ""
                    sent += 1
                else:
                    reminder.status = "failed"
                    reminder.error = str(result.error or "ارسال ناموفق")[:500]
                    failed += 1
                reminder.save(update_fields=["status", "provider_message_id", "sent_at", "error"])
        self.stdout.write(self.style.SUCCESS(f"renewal reminders: sent={sent} skipped={skipped} failed={failed}"))
