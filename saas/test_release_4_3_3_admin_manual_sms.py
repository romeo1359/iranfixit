from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from saas.models import AccountProfile, PlatformAuditLog


class AdminManualSmsTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser(
            username="sms-admin", email="sms-admin@example.test", password="test-only-password"
        )
        self.target = User.objects.create_user(
            username="sms-target", email="sms-target@example.test", password="test-only-password"
        )
        AccountProfile.objects.create(user=self.target, phone="09121234567", status="active")
        self.client.force_login(self.admin)
        self.url = reverse("saas:user_detail", kwargs={"user_id": self.target.pk})

    @patch("saas.views.SmsProviderSetting.current", return_value=SimpleNamespace(provider="maxsms"))
    @patch("saas.views.send_sms", return_value=SimpleNamespace(success=True, message_id="provider-123", error=""))
    def test_manual_sms_uses_profile_phone_audits_result_and_prevents_duplicate_token(self, send, provider):
        payload = {
            "action": "send_manual_sms",
            "request_token": "manual-sms-idempotency-token-0001",
            "message": "پیام آزمایشی برای کاربر",
            "confirm_send": "on",
        }
        first = self.client.post(self.url, payload)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.args[1], "09121234567")
        self.assertEqual(send.call_args.args[2], payload["message"])
        audit = PlatformAuditLog.objects.get(
            action="manual_sms_sent", target_user=self.target,
            metadata__request_token=payload["request_token"],
        )
        self.assertEqual(audit.metadata["delivery_status"], "submitted")
        self.assertEqual(audit.metadata["phone_last4"], "4567")
        self.assertNotIn(payload["message"], str(audit.metadata))

        duplicate = self.client.post(self.url, payload)
        self.assertEqual(duplicate.status_code, 302)
        self.assertEqual(send.call_count, 1)

    def test_manual_sms_requires_explicit_confirmation(self):
        with patch("saas.views.SmsProviderSetting.current", return_value=SimpleNamespace(provider="maxsms")), \
             patch("saas.views.send_sms") as send:
            response = self.client.post(self.url, {
                "action": "send_manual_sms",
                "request_token": "manual-sms-idempotency-token-0002",
                "message": "این پیام نباید ارسال شود",
            })
        self.assertEqual(response.status_code, 302)
        send.assert_not_called()
        self.assertFalse(PlatformAuditLog.objects.filter(action="manual_sms_sent", target_user=self.target).exists())
