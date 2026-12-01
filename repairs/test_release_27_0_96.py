from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]


class Release27096DeviceTypeCatalogTests(SimpleTestCase):
    def test_reception_device_types_are_not_hardcoded(self):
        source = (ROOT / "repairs" / "repair_entry_views.py").read_text(encoding="utf-8")
        self.assertIn('if item.item_type == "device_type" and item.name', source)
        self.assertNotIn('device_types = ["گوشی", "تبلت", "لپ تاپ", "گجت"]', source)
        self.assertNotIn('for required_device_type in ("لپ تاپ", "گجت")', source)
        template = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertIn("هیچ نوع دستگاه فعالی در داده‌های پایه تعریف نشده است", template)
        self.assertIn('match_active_device_type(item.category, active_device_type_names)', source)

    def test_posted_device_type_must_be_active_in_superadmin_catalog(self):
        source = (ROOT / "repairs" / "repair_services.py").read_text(encoding="utf-8")
        self.assertIn('item_type="device_type", is_active=True', source)
        self.assertIn('errors["repair_type"] = "این نوع دستگاه در داده‌های پایه سامانه فعال نیست', source)
