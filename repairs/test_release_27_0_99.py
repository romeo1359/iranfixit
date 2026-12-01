from pathlib import Path
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]


class Release27099ReceptionCatalogTests(SimpleTestCase):
    def test_reception_has_no_hardcoded_phone_type_default(self):
        entry = (ROOT / "repairs" / "repair_entry_views.py").read_text(encoding="utf-8")
        services = (ROOT / "repairs" / "repair_services.py").read_text(encoding="utf-8")
        template = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertNotIn('or "گوشی"', entry)
        self.assertNotIn('else "گوشی موبایل"', services)
        self.assertNotIn("||'گوشی موبایل'", template)

    def test_reception_catalog_search_is_master_only(self):
        template = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertIn("source=master", template)
        self.assertIn("device_type=${encodeURIComponent(currentRepairTypeValue())}", template)
        self.assertIn("داده‌های پایه تغییر نمی‌کنند", template)

    def test_imei_lookup_does_not_create_catalog_rows(self):
        source = (ROOT / "repairs" / "imei_views.py").read_text(encoding="utf-8")
        start = source.index("def ensure_identity_in_platform_catalog")
        end = source.index("def persist_imei_identity_after_acceptance", start)
        resolver_body = source[start:end]
        self.assertNotIn("ensure_catalog_identity(", resolver_body)
        self.assertIn("never create", resolver_body)
        self.assertIn("auto_selectable = bool(catalog_match)", source)

    def test_legacy_device_type_aliases_resolve_to_active_superadmin_label(self):
        source = (ROOT / "saas" / "analytics" / "catalog.py").read_text(encoding="utf-8")
        self.assertIn('"mobile": ("گوشی", "موبایل", "گوشی موبایل"', source)
        self.assertIn("def match_active_device_type", source)
        self.assertIn("an active catalog type must still exist", source)

    def test_device_ui_filters_models_by_type_and_brand(self):
        template = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertIn("deviceModelCatalog", template)
        self.assertIn("row.device_type===type", template)
        self.assertIn("async function fetchCatalogBrands", template)
        self.assertIn("async function fetchCatalogModels", template)
        self.assertNotIn('id="extraDeviceForm"', template)
        self.assertNotIn('id="extraIssue"', template)
        self.assertIn("updateDeviceCatalogPolicy", template)

    def test_topbar_tracking_code_search_canonicalizes_sms_format(self):
        from repairs.repair_flow_views import normalize_online_tracking_search_code

        self.assertEqual(
            normalize_online_tracking_search_code("est abcd2345efgh"),
            "EST-ABCD2345EFGH",
        )
        self.assertEqual(
            normalize_online_tracking_search_code("IFR-ABCD۲۳۴۵EFGH"),
            "IFR-ABCD2345EFGH",
        )
        self.assertEqual(normalize_online_tracking_search_code("not-a-tracking-code"), "")

    def test_statement_repairs_are_bounded_and_receipt_opens_case_report(self):
        people_views = (ROOT / "repairs" / "people_views.py").read_text(encoding="utf-8")
        template = (ROOT / "templates" / "repairs" / "people_statement.html").read_text(encoding="utf-8")
        self.assertIn("Paginator(invoice_rows, 105)", people_views)
        self.assertIn("invoice_row.statement_issue_title", people_views)
        self.assertIn("repairs:case_report", template)
        self.assertIn("invoice.statement_issue_title", template)

    def test_reception_catalog_is_loaded_on_demand_and_avoids_unbounded_html_payload(self):
        entry = (ROOT / "repairs" / "repair_entry_views.py").read_text(encoding="utf-8")
        template = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertNotIn("device_model_catalog_json", entry)
        self.assertNotIn("device_model_options", entry)
        self.assertIn("mode:'models'", template)
        self.assertIn("limit:'100'", template)
        self.assertIn("async function fetchCatalogModels", template)
        self.assertIn("accessory_counts", entry)

    def test_reception_reads_issue_catalog_in_public_schema_and_groups_each_device(self):
        entry = (ROOT / "repairs" / "repair_entry_views.py").read_text(encoding="utf-8")
        template = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        catalog_query = entry[entry.index("def render_repair_create"):entry.index("catalog_brands =", entry.index("def render_repair_create"))]
        self.assertIn("with public_schema_context():", catalog_query)
        self.assertIn('"customer_issue"', catalog_query)
        self.assertIn('"image_file", "image_url"', catalog_query)
        self.assertNotIn('"image",', catalog_query)
        self.assertIn("issue_categories_json", entry)
        self.assertIn("setupReceptionDeviceTabs", template)
        self.assertIn("devicePanePrimary", template)
        self.assertIn("selectReceptionDevice", template)
        self.assertIn("captureReceptionDevice", template)
        self.assertIn('id="addDeviceEntry"', template)
        self.assertIn("عیب و متعلقات گوشی اول", template)
        self.assertIn('name="reported_issue"', template)
        self.assertNotIn("راهنمایی با هوش مصنوعی", template)

    def test_reception_device_tabs_and_fields_use_full_width_grid_tracks(self):
        template = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertIn(".imei-panel{grid-template-columns:minmax(0,1fr)!important}", template)
        self.assertIn(".imei-panel>.reception-device-tabs,.imei-panel>.reception-device-pane", template)
        self.assertIn(".reception-device-pane>.device-fields-grid{grid-column:1/-1!important;width:100%!important", template)

    def test_delivery_confirmation_offers_next_operational_actions(self):
        views = (ROOT / "repairs" / "repair_flow_views.py").read_text(encoding="utf-8")
        template = (ROOT / "templates" / "repairs" / "detail.html").read_text(encoding="utf-8")
        self.assertIn("?delivery=complete", views)
        self.assertIn("delivery_completed_now", views)
        self.assertIn("repairs:create", template)
        self.assertIn("چاپ فاکتور", template)
        self.assertIn("آمادهٔ تحویل", template)


class MultiDeviceReceptionTests(SimpleTestCase):
    @patch("repairs.models.Repair.objects.filter")
    @patch("saas.services.active_subscription_for")
    def test_monthly_free_plan_limit_counts_every_device_in_the_batch(self, active_subscription, repair_filter):
        from saas.services import repair_acceptance_limit_state

        active_subscription.return_value = SimpleNamespace(
            plan=SimpleNamespace(max_repairs_per_month=45)
        )
        repair_filter.return_value.count.return_value = 44
        organization = SimpleNamespace(pk=7)

        one_left = repair_acceptance_limit_state(organization, requested_count=1)
        two_requested = repair_acceptance_limit_state(organization, requested_count=2)

        self.assertTrue(one_left["allowed"])
        self.assertEqual(one_left["remaining"], 1)
        self.assertFalse(two_requested["allowed"])

    def test_structured_device_payload_keeps_independent_issue_accessories_password_and_estimate(self):
        from repairs.repair_services import parse_extra_device_records

        rows, error = parse_extra_device_records({
            "extra_devices_payload": json.dumps([{
                "imei": "000000000000000",
                "device_type": "گوشی",
                "brand": "Samsung",
                "model": "Galaxy S24",
                "issue": ["تعویض نمایشگر", "باتری"],
                "accessories": ["قاب"],
                "appearance": "روشن",
                "password_type": "pattern",
                "password": "1 ← 2 ← 5 ← 8",
                "estimate": "1250000",
            }])
        })

        self.assertEqual(error, "")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["issue"], "تعویض نمایشگر، باتری")
        self.assertEqual(rows[0]["accessories"], "قاب")
        self.assertEqual(rows[0]["password_type"], "pattern")
        self.assertEqual(rows[0]["estimate"], "1250000")

    def test_batch_intake_enforces_one_monthly_slot_per_device_and_sends_one_receipt(self):
        entry = (ROOT / "repairs" / "repair_entry_views.py").read_text(encoding="utf-8")
        services = (ROOT / "saas" / "services.py").read_text(encoding="utf-8")
        template = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertIn("requested_count=requested_count, lock=True", entry)
        self.assertIn("used + requested_count <= limit", services)
        self.assertIn('"repair_code": receipt_codes', entry)
        self.assertIn('"short_link": receipt_links', entry)
        self.assertIn("One acceptance notification for the customer", entry)
        self.assertIn("هر دستگاه یک پذیرش و کد پیگیری مستقل دارد", template)
