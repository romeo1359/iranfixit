from pathlib import Path

from django.test import SimpleTestCase


class DeviceIntakeUiReleaseTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.template = Path('templates/repairs/create.html').read_text(encoding='utf-8')

    def test_device_type_semantic_blocks_have_explicit_layout_rules(self):
        self.assertIn('.device-type-block{', self.template)
        self.assertIn('grid-column:1/-1', self.template)
        self.assertIn('.device-type-cards{display:grid', self.template)
        self.assertIn('.device-catalog-policy{', self.template)

    def test_identifier_is_a_full_width_step(self):
        self.assertIn('class="field span-12" id="imeiField"', self.template)
        self.assertIn('class="field span-12" id="serialField"', self.template)
        self.assertIn('شناسه دستگاه (IMEI)', self.template)
        self.assertIn('شماره سریال دستگاه (SN)', self.template)

    def test_device_form_has_clear_progressive_labels(self):
        self.assertIn('برند', self.template)
        self.assertIn('مدل دستگاه', self.template)
        self.assertIn('وضعیت ظاهری/روشن بودن', self.template)

    def test_device_ui_has_tablet_and_phone_breakpoints(self):
        self.assertIn('@media(max-width:1200px)', self.template)
        self.assertIn('@media(max-width:760px)', self.template)
        self.assertIn('@media(max-width:420px)', self.template)
