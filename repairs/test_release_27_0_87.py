from decimal import Decimal

from django.test import SimpleTestCase

from saas.analytics.pricing import _robust_stats, _trend_signal


class SmartRepairPricingV2Tests(SimpleTestCase):
    def test_extreme_outlier_does_not_drive_recommendation(self):
        stats = _robust_stats(
            [
                Decimal("1000000"), Decimal("1050000"), Decimal("1100000"),
                Decimal("1120000"), Decimal("1150000"), Decimal("1180000"),
                Decimal("1200000"), Decimal("12000000"),
            ],
            minimum_sample=3,
        )
        self.assertEqual(stats["outliers_removed"], 1)
        self.assertLess(stats["median"], Decimal("2000000"))

    def test_market_trend_is_damped_and_capped(self):
        recent = _robust_stats([150, 155, 160, 158], minimum_sample=3)
        previous = _robust_stats([100, 102, 98, 101], minimum_sample=3)
        trend = _trend_signal(recent, previous)
        self.assertTrue(trend["available"])
        self.assertGreater(trend["market_percent"], trend["applied_percent"])
        self.assertLessEqual(trend["applied_percent"], 18)

    def test_tiny_price_movement_is_not_treated_as_trend(self):
        recent = _robust_stats([101, 102, 100, 101], minimum_sample=3)
        previous = _robust_stats([100, 100, 101, 99], minimum_sample=3)
        trend = _trend_signal(recent, previous)
        self.assertFalse(trend["available"])
        self.assertEqual(trend["applied_percent"], 0)
