from django.test import SimpleTestCase

from repairs.people_views import _phone_value_matches
from repairs.view_support import canonical_iran_mobile


class ReceptionPhoneLookupCompatibilityTests(SimpleTestCase):
    def test_exact_match_accepts_legacy_phone_presentations(self):
        query = "09132644900"
        samples = (
            "09132644900",
            "+98 913 264 4900",
            "0098-913-264-4900",
            "۰۹۱۳ ۲۶۴ ۴۹۰۰",
            "٠٩١٣٢٦٤٤٩٠٠",
        )
        for stored in samples:
            with self.subTest(stored=stored):
                self.assertTrue(_phone_value_matches(stored, query))

    def test_partial_match_accepts_formatted_legacy_phone(self):
        self.assertTrue(_phone_value_matches("+98 913 264 4900", "0913264", contains=True))
        self.assertTrue(_phone_value_matches("۰۹۱۳-۲۶۴-۴۹۰۰", "2644900", contains=True))

    def test_query_is_canonicalized(self):
        self.assertEqual(canonical_iran_mobile("+98 913 264 4900"), "09132644900")
