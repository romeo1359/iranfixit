from types import SimpleNamespace
from uuid import uuid4

from django.test import RequestFactory, SimpleTestCase

from repairs.auction_views import _auction_view_fingerprint


class AuctionViewFingerprintTests(SimpleTestCase):
    def test_fingerprint_handles_client_ip_and_is_stable_for_same_request(self):
        request = RequestFactory().get("/auctions/example/")
        request.user = SimpleNamespace(is_authenticated=False, pk=None)
        request.session = SimpleNamespace(session_key="test-session", create=lambda: None)
        request.META["REMOTE_ADDR"] = "192.0.2.10"
        request.META["HTTP_USER_AGENT"] = "Regression test"
        item = SimpleNamespace(public_id=uuid4())

        first = _auction_view_fingerprint(request, item)
        second = _auction_view_fingerprint(request, item)

        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
