import json
from types import SimpleNamespace
from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from .repair_services import repair_estimate_suggestion
from .public_site_views import public_tracking_hub


class PublicTrackingHubTests(SimpleTestCase):
    factory = RequestFactory()

    def test_dispatches_each_code_type_to_its_existing_flow(self):
        cases = (
            ("repair", "1234567890", "/r/1234567890"),
            ("estimate", "IFR-ABCDEFGHJKLM", "/repair-request/track/IFR-ABCDEFGHJKLM/"),
            ("theft", "THF-ABC12345", "/theft-report/track/THF-ABC12345/"),
        )
        for kind, code, expected in cases:
            with self.subTest(kind=kind):
                request = self.factory.get(reverse("public_tracking_hub"), {"kind": kind, "code": code})
                response = public_tracking_hub(request)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], expected)

    @patch("repairs.public_site_views.render", return_value=HttpResponse("hub"))
    def test_invalid_code_stays_on_hub(self, render_mock):
        request = self.factory.get(reverse("public_tracking_hub"), {"kind": "repair", "code": "bad"})
        response = public_tracking_hub(request)
        self.assertEqual(response.status_code, 200)
        self.assertIn("کد رهگیری واردشده معتبر نیست", render_mock.call_args.args[2]["error"])


class IntakeEstimateSpecificityTests(SimpleTestCase):
    @patch("saas.analytics.pricing.smart_repair_price_estimate")
    @patch("saas.analytics.catalog.resolve_catalog_item")
    def test_intake_estimate_requires_exact_canonical_model_and_issue(self, resolve, estimate):
        model = SimpleNamespace(canonical_id="model-uuid")
        issue = SimpleNamespace(canonical_id="issue-uuid")
        resolve.side_effect = [SimpleNamespace(item=model), SimpleNamespace(item=issue)]
        estimate.return_value = {"available": False, "count": 0}
        request = RequestFactory().get(
            "/repairs/estimate/",
            {"brand": "Samsung", "model": "Galaxy A", "issues": "تعویض صفحه"},
        )
        request.organization = SimpleNamespace(province="", city="")

        response = repair_estimate_suggestion(request)

        self.assertFalse(json.loads(response.content)["available"])
        estimate.assert_called_once_with(
            model="model-uuid",
            issue="issue-uuid",
            province="",
            city="",
            minimum_sample=3,
            require_model_issue=True,
        )
