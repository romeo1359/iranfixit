from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]


class Release27089WorkflowTests(SimpleTestCase):
    def test_workshop_internal_roles_are_limited_in_creation_ui(self):
        source = (ROOT / "saas" / "views.py").read_text(encoding="utf-8")
        self.assertIn(
            'allowed_roles = [("secretary", "منشی"), ("technician", "تعمیرکار داخلی"), ("accountant", "حسابدار"), ("reception", "پذیرش")]',
            source,
        )

    def test_final_responsible_technician_uses_owner_and_internal_selector(self):
        flow = (ROOT / "repairs" / "repair_flow_views.py").read_text(encoding="utf-8")
        support = (ROOT / "repairs" / "view_support.py").read_text(encoding="utf-8")
        self.assertGreaterEqual(flow.count("responsible_technicians_for_workshop(organization)"), 2)
        self.assertIn("active_internal_technician_membership_rows", support)
        self.assertIn("reconcile_workshop_owner_technician", support)

    def test_new_issue_picker_can_show_every_active_option(self):
        template = (ROOT / "templates" / "repairs" / "work.html").read_text(encoding="utf-8")
        javascript = (ROOT / "repairs" / "static" / "repairs" / "js" / "suggestion-select.js").read_text(encoding="utf-8")
        self.assertIn('data-suggest-show-all="true"', template)
        self.assertIn('select.dataset.suggestShowAll', javascript)

    def test_qa_workshop_seed_has_requested_default_password(self):
        command = (ROOT / "saas" / "management" / "commands" / "seed_qa_workshops.py").read_text(encoding="utf-8")
        self.assertIn('default="123456"', command)
        for role in ("secretary", "technician", "accountant", "reception"):
            self.assertIn(f'("{role}",', command)
