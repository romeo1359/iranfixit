from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]


class Release27091WorkshopWorkflowTests(SimpleTestCase):
    def test_superadmin_public_user_roles_do_not_offer_standalone_technician(self):
        source = (ROOT / "saas" / "views.py").read_text(encoding="utf-8")
        block = source.split("SAAS_PUBLIC_ROLE_CHOICES = [", 1)[1].split("]", 1)[0]
        self.assertNotIn('(\"technician\"', block)

    def test_partner_workshops_are_linked_and_invites_have_topbar_badge(self):
        base = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
        context = (ROOT / "repairs" / "context_processors.py").read_text(encoding="utf-8")
        self.assertIn("تعمیرگاه‌های همکار", base)
        self.assertIn("topbar_outsource_invitation_count", base)
        self.assertIn('target_organization_id=organization.pk, status="pending"', context)

    def test_internal_staff_list_has_edit_workflow(self):
        view = (ROOT / "saas" / "views.py").read_text(encoding="utf-8")
        template = (ROOT / "templates" / "saas" / "workshop_staff.html").read_text(encoding="utf-8")
        self.assertIn('elif action == "edit":', view)
        self.assertIn('name="action" value="edit"', template)
        self.assertIn("تعمیرکار داخلی", template)

    def test_registration_requires_province_and_city_and_has_city_centered_map(self):
        template = (ROOT / "templates" / "auth" / "register.html").read_text(encoding="utf-8")
        self.assertIn('id="province" name="province" required', template)
        self.assertIn('id="city" name="city"', template)
        self.assertIn('id="registerMap"', template)
        self.assertIn("centerRegisterMapByArea(true)", template)
        self.assertIn("نقشه بر اساس شهرستان انتخاب‌شده", template)

    def test_laptop_and_gadget_intake_store_serial_number(self):
        model = (ROOT / "devices" / "models.py").read_text(encoding="utf-8")
        template = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        entry = (ROOT / "repairs" / "repair_entry_views.py").read_text(encoding="utf-8")
        self.assertIn("serial_number = models.CharField", model)
        self.assertIn('name="serial_number"', template)
        self.assertIn("isSerialDeviceType", template)
        self.assertIn("serial_number=extra_serial", entry)
