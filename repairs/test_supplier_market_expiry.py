from datetime import timedelta
from types import SimpleNamespace

from django.test import SimpleTestCase
from django.template.loader import get_template
from django.utils import timezone

from repairs.parts_views import _shipping_method_choices_for_rank, _supplier_part_request_is_archived


class SupplierMarketExpiryTests(SimpleTestCase):
    def test_request_is_active_at_exactly_48_hours(self):
        now = timezone.now()
        request = SimpleNamespace(created_at=now - timedelta(hours=48))

        self.assertFalse(_supplier_part_request_is_archived(request, now=now))

    def test_request_moves_to_archive_after_48_hours(self):
        now = timezone.now()
        request = SimpleNamespace(created_at=now - timedelta(hours=48, seconds=1))

        self.assertTrue(_supplier_part_request_is_archived(request, now=now))

    def test_missing_creation_time_fails_closed_to_archive(self):
        self.assertTrue(_supplier_part_request_is_archived(SimpleNamespace(created_at=None)))

    def test_supplier_dashboard_templates_compile(self):
        self.assertIsNotNone(get_template("repairs/parts_market_seller.html"))
        self.assertIsNotNone(get_template("repairs/partials/part_request_seller_card.html"))
        self.assertIsNotNone(get_template("repairs/supplier_dashboard.html"))
        self.assertIsNotNone(get_template("repairs/supplier_settings.html"))

    def test_same_city_offers_only_pickup_or_motorcycle_courier(self):
        methods = dict(_shipping_method_choices_for_rank(0))
        self.assertEqual(set(methods), {"pickup", "courier"})

    def test_remote_requests_remain_quoteable_with_remote_shipping(self):
        methods = dict(_shipping_method_choices_for_rank(2))
        self.assertTrue(methods)
        self.assertNotIn("pickup", methods)
