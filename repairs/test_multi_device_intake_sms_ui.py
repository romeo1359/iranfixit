from pathlib import Path

from django.test import SimpleTestCase

from repairs.sms_templates import (
    DEFAULT_SMS_TEMPLATES,
    SMS_QUICK_VARIABLE_CANDIDATES_BY_CODE,
    sms_pattern_variable_order,
    validate_sms_template_payload,
)


ROOT = Path(__file__).resolve().parents[1]


class MultiDeviceIntakeSmsAndUiTests(SimpleTestCase):
    def test_acceptance_sms_reports_count_and_receipt_codes_not_device_models(self):
        template = DEFAULT_SMS_TEMPLATES["repair_received"]
        self.assertIn("%device_count%", template["body"])
        self.assertIn("%repair_code%", template["body"])
        self.assertNotIn("%device%", template["body"])
        self.assertNotIn("%device_model%", template["body"])
        self.assertEqual(
            sms_pattern_variable_order(template["body"]),
            ["device_count", "repair_code", "short_link"],
        )
        self.assertEqual(
            SMS_QUICK_VARIABLE_CANDIDATES_BY_CODE["repair_received"],
            ("device_count", "repair_code", "short_link"),
        )
        valid, error = validate_sms_template_payload(template["body"], "pattern", "acceptance-pattern")
        self.assertTrue(valid, error)

    def test_intake_queues_single_sms_with_all_receipt_numbers_and_count(self):
        source = (ROOT / "repairs" / "repair_entry_views.py").read_text(encoding="utf-8")
        self.assertIn('"device_count": str(len(all_accepted_repairs))', source)
        self.assertIn('"repair_code": receipt_codes', source)
        self.assertIn('"short_link": receipt_links', source)
        self.assertEqual(source.count('"repair_received",'), 1)

    def test_switching_devices_does_not_dispatch_pattern_change_event(self):
        source = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        restore = source.split("function restoreReceptionDevice(row={}){", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("syncPasswordTypeUI()", restore)
        self.assertNotIn("dispatchEvent(new Event('change'", restore)
        self.assertIn("passwordType.onchange=()=>{", source)
        self.assertIn("if(isPattern)showPatternModal()", source)

    def test_fault_and_accessory_options_wait_for_search_and_pattern_action_is_icon_only(self):
        source = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertIn("if(!hasQuery){issueCatalog.replaceChildren();return;}", source)
        self.assertIn("if(!query){accessoryCatalog.hidden=true;accessoryCatalog.replaceChildren();return;}", source)
        self.assertIn('class="inline-icon-action pattern-open-btn"', source)
        self.assertIn('aria-label="ویرایش پترن"', source)

