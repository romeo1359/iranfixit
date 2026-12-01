from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from repairs.outsource_views import (
    _masked_device_identifier,
    _outsource_final_repair_state,
    _outsource_issue_title,
    _outsource_result_summary,
    _outsource_technical_summary,
    _selected_issue_ids,
    _sms_mobile,
)


class OutsourceScopeTests(SimpleTestCase):
    def test_only_selected_issue_and_safe_technical_context_are_shared(self):
        repair = SimpleNamespace(problem=(
            "عیب اعلام شده: آب خوردگی و خرابی سوکت شارژ 09121234567\n"
            "وضعیت ظاهری: خط روی قاب\n"
            "لوازم جانبی: شارژر\n"
            "شناسه دستگاه: IMEI 356789012345678\n"
            "مبلغ بیعانه: 500000\n"
            "هزینه تقریبی: 900000"
        ))
        shared = _outsource_technical_summary(repair, "خرابی سوکت شارژ")
        self.assertIn("عیب اعلام شده: خرابی سوکت شارژ", shared)
        self.assertIn("وضعیت ظاهری: خط روی قاب", shared)
        self.assertIn("لوازم جانبی: شارژر", shared)
        self.assertNotIn("آب خوردگی", shared)
        self.assertNotIn("09121234567", shared)
        self.assertNotIn("356789012345678", shared)
        self.assertNotIn("بیعانه", shared)
        self.assertNotIn("هزینه تقریبی", shared)

    def test_device_identifier_is_only_shared_as_short_masked_suffix(self):
        device = SimpleNamespace(imei="356789012345678", serial_number="")
        self.assertEqual(_masked_device_identifier(device), "IMEI:***345678")

    def test_remote_outcome_does_not_close_other_open_defects_or_failed_issue(self):
        self.assertEqual(_outsource_final_repair_state("success", False), ("done", "success"))
        self.assertEqual(_outsource_final_repair_state("success", True), ("repairing", "pending"))
        self.assertEqual(_outsource_final_repair_state("failed", False), ("repairing", "pending"))
        self.assertEqual(_outsource_final_repair_state("no_action", True), ("repairing", "pending"))

    def test_selected_outsource_defects_are_deduplicated_and_must_be_valid(self):
        self.assertEqual(_selected_issue_ids(["12", "15", "12"]), [12, 15])
        with self.assertRaises(ValidationError):
            _selected_issue_ids([])
        with self.assertRaises(ValidationError):
            _selected_issue_ids(["12", "other"])

    def test_multi_defect_summary_and_sms_recipient_normalization(self):
        job = SimpleNamespace(reported_issue="عیب‌های اعلام‌شده: آب خوردگی، خرابی سوکت")
        self.assertEqual(_outsource_issue_title(job), "آب خوردگی، خرابی سوکت")
        self.assertEqual(_sms_mobile("+98 912 123 4567"), "09121234567")
        self.assertEqual(_sms_mobile("۰۹۱۲۱۲۳۴۵۶۷"), "09121234567")
        self.assertEqual(_sms_mobile("021123456"), "")

    def test_per_defect_results_keep_costs_and_mark_mixed_outcome(self):
        issues = [
            SimpleNamespace(target_result="success", target_cost_toman=125000),
            SimpleNamespace(target_result="failed", target_cost_toman=0),
        ]
        self.assertEqual(_outsource_result_summary(issues), ("partial", 125000))
        self.assertEqual(_outsource_result_summary([
            SimpleNamespace(target_result="success", target_cost_toman=125000),
            SimpleNamespace(target_result="success", target_cost_toman=75000),
        ]), ("success", 200000))
        self.assertEqual(_outsource_result_summary([
            SimpleNamespace(target_result="success", target_cost_toman=125000),
            SimpleNamespace(target_result="", target_cost_toman=0),
        ]), ("", 125000))
