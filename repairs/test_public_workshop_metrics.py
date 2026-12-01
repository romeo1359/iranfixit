from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from repairs.public_site_views import _public_workshop_metrics


class PublicWorkshopMetricTests(SimpleTestCase):
    @override_settings(ENABLE_DJANGO_TENANTS=True)
    @patch("django_tenants.utils.schema_context")
    @patch("repairs.public_site_views.connection.vendor", "postgresql")
    @patch("repairs.public_site_views.Repair.all_objects.filter")
    def test_public_metrics_use_explicit_tenant_scope_without_request_context(
        self, filtered, schema_context
    ):
        organization = SimpleNamespace(pk=680, schema_name="tenant_680")
        queryset = filtered.return_value
        queryset.aggregate.return_value = {
            "acceptance_count": 189,
            "successful_count": 159,
            "resolved_count": 170,
        }

        metrics = _public_workshop_metrics(organization)

        filtered.assert_called_once_with(organization_id=680)
        schema_context.assert_called_once_with("tenant_680")
        queryset.aggregate.assert_called_once()
        self.assertEqual(metrics["acceptance_count"], 189)
        self.assertEqual(metrics["successful_count"], 159)
        self.assertEqual(metrics["resolved_count"], 170)
        self.assertEqual(metrics["success_rate"], 94)
