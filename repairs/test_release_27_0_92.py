from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]


class Release27092FinalUxTests(SimpleTestCase):
    def test_theft_report_is_security_center_wizard(self):
        template = (ROOT / "templates" / "public_theft_report.html").read_text(encoding="utf-8")
        self.assertIn("مرکز امنیت IMEI ایران فیکسیت", template)
        self.assertIn("data-wizard-step=\"4\"", template)
        self.assertIn("حریم خصوصی در اولویت است", template)
        self.assertIn("استعلام سریع وضعیت IMEI", template)
        self.assertIn("سامانه دستگاه را ردیابی GPS نمی‌کند", template)

    def test_theft_redesign_preserves_critical_integration_ids(self):
        template = (ROOT / "templates" / "public_theft_report.html").read_text(encoding="utf-8")
        for identifier in (
            'id="theftForm"', 'id="imei"', 'id="deviceBrand"', 'id="deviceModel"',
            'id="otpToken"', 'id="otpCode"', 'id="theftMap"', 'id="wizardSubmit"',
            'id="inquiryImei"', 'id="inquiryBtn"',
        ):
            self.assertIn(identifier, template)

    def test_internal_staff_person_sync_is_tenant_scoped(self):
        source = (ROOT / "saas" / "views.py").read_text(encoding="utf-8")
        self.assertIn("PersonProfile.objects.filter(organization=organization, phone=old_phone)", source)
        self.assertIn("PersonProfile.objects.filter(organization=organization, phone=phone)", source)
