from django.test import SimpleTestCase, override_settings

from .imei_history import imei_history_hash, normalize_imei


class ImeiHistoryPrivacyTests(SimpleTestCase):
    @override_settings(SECRET_KEY="test-imei-history-secret")
    def test_lookup_key_is_hmac_and_normalizes_digits(self):
        imei = "۳۵۳۹۱۸۰۸۱۲۳۴۵۶۷"
        normalized = normalize_imei(imei)
        digest = imei_history_hash(imei)
        self.assertEqual(normalized, "353918081234567")
        self.assertEqual(len(digest), 64)
        self.assertNotIn(normalized, digest)
        self.assertEqual(digest, imei_history_hash(normalized))

    def test_invalid_and_placeholder_imeis_are_not_indexed(self):
        self.assertEqual(normalize_imei("000000000000000"), "")
        self.assertEqual(normalize_imei("12345"), "")
        self.assertEqual(imei_history_hash("000000000000000"), "")
