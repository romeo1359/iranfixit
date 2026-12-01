from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from repairs import parts_views


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "supplier-market-cache-test",
        }
    }
)
class SupplierMarketCacheTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_reuses_only_the_same_supplier_and_filter_snapshot(self):
        seller_a = SimpleNamespace(user_id=101, pk=201)
        seller_b = SimpleNamespace(user_id=102, pk=202)
        location = {"city": "تهران", "province": "تهران", "country": "ایران"}
        result = [{"request": "sanitized"}]

        with patch.object(parts_views, "_build_supplier_market_requests", return_value=result) as build:
            first = parts_views._supplier_market_requests(seller_a, location, query="lcd")
            second = parts_views._supplier_market_requests(seller_a, location, query="lcd")
            other_supplier = parts_views._supplier_market_requests(seller_b, location, query="lcd")

        self.assertEqual(first, result)
        self.assertEqual(second, result)
        self.assertEqual(other_supplier, result)
        self.assertEqual(build.call_count, 2)
