from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from datetime import date, datetime, timedelta, timezone

from django.test import RequestFactory, SimpleTestCase

from devices.models import TacDeviceIdentity
from repairs.repair_flow_views import can_delete_untouched_repair
from repairs.view_support import status_sms_requested
from saas.cross_tenant_metrics import platform_operational_rows
from saas.views import _dashboard_city_label


ROOT = Path(__file__).resolve().parents[1]


class OfflineReceptionRetirementTests(SimpleTestCase):
    def test_offline_reception_assets_and_route_are_removed(self):
        self.assertFalse((ROOT / "repairs/static/repairs/js/offline-app.js").exists())
        self.assertFalse((ROOT / "repairs/static/repairs/js/offline-reception.js").exists())
        urls = (ROOT / "repairs/urls.py").read_text(encoding="utf-8")
        base = (ROOT / "templates/base.html").read_text(encoding="utf-8")
        self.assertNotIn("offline_reception_ping", urls)
        self.assertNotIn("offline-app.js", base)


class StatusSmsChoiceTests(SimpleTestCase):
    def test_sms_is_sent_only_when_user_keeps_cta_enabled(self):
        factory = RequestFactory()
        self.assertTrue(status_sms_requested(factory.post("/status/", {"send_status_sms": "on"})))
        self.assertFalse(status_sms_requested(factory.post("/status/", {})))

    def test_status_forms_expose_single_clear_sms_choice(self):
        for relative in (
            "templates/repairs/work.html",
            "templates/repairs/outcome.html",
            "templates/repairs/return_repair.html",
            "templates/repairs/deliver.html",
            "templates/repairs/waiting_coordination.html",
            "templates/repairs/waiting_part.html",
        ):
            self.assertIn("status_sms_toggle.html", (ROOT / relative).read_text(encoding="utf-8"), relative)


class UntouchedRepairDeletionTests(SimpleTestCase):
    @staticmethod
    def _relation(exists=False):
        relation = MagicMock()
        relation.filter.return_value.exists.return_value = exists
        relation.exists.return_value = exists
        return relation

    def test_only_pristine_repairing_admission_is_deletable(self):
        repair = SimpleNamespace(
            status="repairing",
            repair_result="pending",
            result_note="",
            issue_costs=self._relation(False),
            part_requests=self._relation(False),
            inventory_movements=self._relation(False),
            payment_transactions=self._relation(False),
            ai_guidances=self._relation(False),
        )
        with patch("repairs.repair_flow_views.Invoice.all_objects") as invoices:
            invoices.filter.return_value.first.return_value = None
            self.assertTrue(can_delete_untouched_repair(repair))
            repair.result_note = "اقدام تعمیرکار"
            self.assertFalse(can_delete_untouched_repair(repair))


class ImeiPersistenceTests(SimpleTestCase):
    def test_provider_values_are_bounded_before_database_write(self):
        empty = MagicMock()
        empty.first.return_value = None
        empty.filter.return_value = empty
        empty.order_by.return_value = empty
        with patch.object(TacDeviceIdentity, "objects") as objects:
            objects.filter.return_value = empty
            TacDeviceIdentity.remember(
                "12345678",
                "ب" * 140,
                "م" * 220,
                "ن" * 240,
                sample_imei="123456789012345",
            )
            values = objects.create.call_args.kwargs
            self.assertEqual(len(values["brand"]), 100)
            self.assertEqual(len(values["technical_model"]), 160)
            self.assertEqual(len(values["marketing_name"]), 160)

    def test_delivery_form_collects_missing_successful_imei(self):
        template = (ROOT / "templates/repairs/deliver.html").read_text(encoding="utf-8")
        self.assertIn('name="delivery_imei"', template)


class BrandingAndLegacyReviewTests(SimpleTestCase):
    def test_primary_auth_pages_use_correct_brand(self):
        for relative in (
            "templates/public_home.html",
            "templates/auth/register.html",
            "templates/auth/forgot_password.html",
        ):
            content = (ROOT / relative).read_text(encoding="utf-8")
            self.assertIn("ایران فیکسیت", content, relative)
            self.assertNotIn("ایران فیکیست", content, relative)

    def test_legacy_review_is_explicit_and_one_time(self):
        people_view = (ROOT / "repairs/people_views.py").read_text(encoding="utf-8")
        people_template = (ROOT / "templates/repairs/people.html").read_text(encoding="utf-8")
        self.assertIn('get_object_or_404(model, pk=int(object_id), needs_review=True)', people_view)
        self.assertIn('value="finalize_legacy_person"', people_template)
        self.assertIn('name="financial_status"', people_template)


class DashboardCityAccuracyTests(SimpleTestCase):
    def test_city_spelling_variants_are_ranked_together(self):
        self.assertEqual(_dashboard_city_label("  شهر كاشان\u200c  "), "کاشان")
        self.assertEqual(_dashboard_city_label("شهرستان يزد"), "یزد")

    def test_operational_union_includes_profile_city_without_parameter_drift(self):
        organization = SimpleNamespace(pk=7, id=7, schema_name="tenant_7", city="")
        captured = {}

        def capture(branches, param_groups):
            captured["sql"] = branches[0]
            captured["params"] = param_groups[0]
            return []

        now = datetime(2026, 8, 24, 12, tzinfo=timezone.utc)
        with patch("saas.cross_tenant_metrics._eligible_organizations", return_value=([organization], 0)), patch(
            "saas.cross_tenant_metrics._execute_union_batches", side_effect=capture
        ):
            rows, missing = platform_operational_rows(
                [organization],
                now=now,
                since_day=now - timedelta(days=1),
                since_three_days=now - timedelta(days=3),
                today=date(2026, 8, 24),
                yesterday=date(2026, 8, 23),
                previous_month_start=date(2026, 7, 1),
                previous_month_end=date(2026, 7, 31),
                month_start=date(2026, 8, 1),
                chart_start=date(2026, 8, 18),
            )

        self.assertEqual(rows, [])
        self.assertEqual(missing, 0)
        self.assertIn("AS workshop_city", captured["sql"])
        self.assertEqual(captured["sql"].count("%s"), len(captured["params"]))


class DatabaseConnectionBudgetTests(SimpleTestCase):
    def test_asgi_database_connections_are_not_persisted(self):
        settings_source = (ROOT / "config/settings.py").read_text(encoding="utf-8")
        compose_source = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn('os.getenv("POSTGRES_CONN_MAX_AGE", "0")', settings_source)
        self.assertIn("POSTGRES_MAX_CONNECTIONS:-24", compose_source)

    def test_runtime_secrets_and_backups_are_excluded_from_images(self):
        dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
        for entry in ("server-backups/", "vapid/", "artifacts/", "logs/"):
            self.assertIn(entry, dockerignore)
