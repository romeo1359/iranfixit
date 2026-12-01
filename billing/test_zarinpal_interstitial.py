from django.http import Http404
from django.test import RequestFactory, SimpleTestCase, override_settings
from types import SimpleNamespace
from unittest.mock import patch

from .gateways import _start_zarinpal, zarinpal_interstitial_url
from .payment_views import zarinpal_continue


@override_settings(
    ALLOWED_HOSTS=["iranfixit.ir", "testserver"],
    PAYMENT_PUBLIC_SITE_URL="https://iranfixit.ir",
    PUBLIC_SITE_URL="https://iranfixit.ir",
    ZARINPAL_CHECKOUT_BASE_URL="https://www.zarinpal.com/pg/StartPay",
)
class ZarinpalInterstitialTests(SimpleTestCase):
    def test_start_url_is_first_party_and_not_psp_direct(self):
        url = zarinpal_interstitial_url("A0123456789")
        self.assertTrue(url.startswith("https://iranfixit.ir/payment/zarinpal/continue/"))
        self.assertNotIn("zarinpal.com", url)

    def test_interstitial_sends_referrer_policy_and_uses_authority(self):
        request = RequestFactory().get(
            "/payment/zarinpal/continue/A0123456789/",
            HTTP_HOST="iranfixit.ir",
        )
        response = zarinpal_continue(request, "A0123456789")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Referrer-Policy"], "strict-origin-when-cross-origin")
        self.assertContains(response, "https://www.zarinpal.com/pg/StartPay/A0123456789")

    def test_invalid_authority_is_rejected(self):
        request = RequestFactory().get("/payment/zarinpal/continue/not-safe/")
        with self.assertRaises(Http404):
            zarinpal_continue(request, "not-safe/other-host")

    def test_authority_request_carries_the_registered_referrer(self):
        setting = SimpleNamespace(
            sandbox=False,
            request_url="https://api.zarinpal.com/pg/v4/payment/request.json",
            verify_url="https://api.zarinpal.com/pg/v4/payment/verify.json",
            merchant_id="test-merchant",
            timeout_seconds=5,
        )
        payment = SimpleNamespace(amount_toman=25, order_id="test-order")
        response = {"data": {"code": 100, "authority": "A0123456789"}}

        with patch("billing.gateways._post_json", return_value=response) as send_request:
            result = _start_zarinpal(setting, payment, "https://iranfixit.ir/payment/callback/test/", "")

        self.assertEqual(send_request.call_args.kwargs["headers"]["Referer"], "https://iranfixit.ir/")
        self.assertTrue(result.redirect_url.startswith("https://iranfixit.ir/payment/zarinpal/continue/"))
