from datetime import timedelta

import jdatetime
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.template.loader import get_template
from django.utils import timezone
from types import SimpleNamespace

from .card_transfer_services import (
    card_transfer_amounts_match,
    card_transfer_confirmation_amount,
    digits as normalize_digits,
    parse_amount_toman,
    parse_transfer_datetime,
)


class CardTransferPaymentInputTests(SimpleTestCase):
    def test_sms_topup_approval_confirms_net_principal_but_requires_gross_receipt(self):
        invoice = SimpleNamespace(kind="sms_topup", subtotal_toman=50000, tax_amount_toman=5000, amount_toman=55000)
        proof = SimpleNamespace(amount_toman=55000)

        self.assertEqual(card_transfer_confirmation_amount(invoice), 50000)
        self.assertTrue(card_transfer_amounts_match(invoice, proof, 50000))
        self.assertFalse(card_transfer_amounts_match(invoice, proof, 55000))
        self.assertFalse(card_transfer_amounts_match(invoice, SimpleNamespace(amount_toman=55001), 50000))

    def test_other_saas_invoices_still_confirm_full_payable_amount(self):
        invoice = SimpleNamespace(kind="module", subtotal_toman=50000, amount_toman=55000)
        proof = SimpleNamespace(amount_toman=55000)

        self.assertEqual(card_transfer_confirmation_amount(invoice), 55000)
        self.assertTrue(card_transfer_amounts_match(invoice, proof, 55000))
        self.assertFalse(card_transfer_amounts_match(invoice, proof, 50000))

    def test_amount_accepts_persian_digits_and_grouping(self):
        self.assertEqual(parse_amount_toman("۵۰٬۰۰۰"), 50000)
        self.assertEqual(parse_amount_toman("۵۰,۰۰۰"), 50000)

    def test_amount_rejects_invalid_or_non_positive_values(self):
        for value in ("", "abc", "0", "-100"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                parse_amount_toman(value)

    def test_jalali_transfer_date_and_local_time_are_accepted(self):
        yesterday = jdatetime.date.fromgregorian(date=timezone.localdate() - timedelta(days=1))
        parsed = parse_transfer_datetime(yesterday.strftime("%Y/%m/%d"), "۱۲:۳۵")
        self.assertTrue(timezone.is_aware(parsed))
        self.assertEqual(parsed.hour, 12)
        self.assertEqual(parsed.minute, 35)

    def test_future_transfer_is_rejected(self):
        tomorrow = jdatetime.date.fromgregorian(date=timezone.localdate() + timedelta(days=1))
        with self.assertRaises(ValidationError):
            parse_transfer_datetime(tomorrow.strftime("%Y/%m/%d"), "10:00")

    def test_digits_are_normalized_for_tracking_references(self):
        self.assertEqual(normalize_digits("پیگیری ۱۲۳۴٥٦"), "123456")


class CardTransferPaymentTemplateTests(SimpleTestCase):
    def test_payment_and_admin_templates_compile(self):
        for template_name in (
            "saas/module_invoice_pay.html",
            "saas/platform_payment_settings.html",
            "saas/invoices.html",
        ):
            with self.subTest(template_name=template_name):
                self.assertIsNotNone(get_template(template_name))
