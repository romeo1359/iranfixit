from django.test import SimpleTestCase

from repairs.view_support import canonical_iran_mobile, iran_mobile_search_variants


class IranianMobileNormalizationTests(SimpleTestCase):
    def test_canonicalizes_common_legacy_formats(self):
        expected = "09132644900"
        samples = (
            "09132644900",
            "۹۱۳۲۶۴۴۹۰۰",
            "۰۹۱۳-۲۶۴-۴۹۰۰",
            "+98 913 264 4900",
            "0098 913 264 4900",
            "9132644900",
        )
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertEqual(canonical_iran_mobile(sample), expected)

    def test_search_variants_cover_local_and_country_code_forms(self):
        variants = set(iran_mobile_search_variants("09132644900"))
        self.assertEqual(
            variants,
            {"09132644900", "9132644900", "989132644900", "00989132644900"},
        )
