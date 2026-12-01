from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.utils import timezone

from .card_transfer_services import digits, parse_amount_toman, parse_transfer_datetime


class CardTransferInputTests(SimpleTestCase):
    def test_normalizes_persian_card_digits(self):
        self.assertEqual(digits("۶۰۳۷-۹۹۷۵-۱۲۳۴-۵۶۷۸"), "6037997512345678")

    def test_parses_persian_amount_and_separators(self):
        self.assertEqual(parse_amount_toman("۵۰٬۰۰۰"), 50000)

    def test_rejects_non_positive_or_invalid_amount(self):
        for value in ("0", "-10", "abc", ""):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                parse_amount_toman(value)

    def test_parses_local_transfer_time_as_aware_datetime(self):
        parsed = parse_transfer_datetime(timezone.localtime(timezone.now()).replace(tzinfo=None).isoformat(timespec="minutes"))
        self.assertTrue(timezone.is_aware(parsed))

    def test_rejects_transfer_time_in_the_future(self):
        future = timezone.localtime(timezone.now() + timedelta(days=1)).replace(tzinfo=None).isoformat(timespec="minutes")
        with self.assertRaises(ValidationError):
            parse_transfer_datetime(future)
