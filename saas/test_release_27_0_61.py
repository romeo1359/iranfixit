from unittest.mock import patch

from django.test import SimpleTestCase

from saas.views import _platform_operational_report


class DashboardSnapshotPerformanceTests(SimpleTestCase):
    def test_interactive_report_uses_durable_snapshot_without_age_limit(self):
        snapshot = {"receptions_total": 22960, "top_cities": []}

        with (
            patch("saas.views.cache.get", return_value=None),
            patch("saas.views.cache.set"),
            patch("saas.views._dashboard_snapshot_get", return_value=snapshot) as snapshot_get,
            patch(
                "saas.cross_tenant_metrics.platform_operational_rows",
                side_effect=AssertionError("interactive request must not aggregate tenant schemas"),
            ),
        ):
            result = _platform_operational_report()

        self.assertEqual(result, snapshot)
        snapshot_get.assert_called_once_with("operational")
