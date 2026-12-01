from pathlib import Path

from django.contrib.staticfiles import finders
from django.template.loader import render_to_string
from django.test import SimpleTestCase


class TechnicianVoiceAssistantInfrastructureTests(SimpleTestCase):
    def test_partial_contains_safe_technician_routes_and_confirmation(self):
        html = render_to_string("repairs/partials/voice_assistant.html")

        self.assertIn('id="iranfixitVoiceAssistant"', html)
        self.assertIn('data-route-create="/repairs/create/"', html)
        self.assertIn("عملیات حساس فقط با تأیید", html)
        self.assertIn("data-voice-confirm-yes", html)

    def test_static_assets_are_discoverable(self):
        self.assertIsNotNone(finders.find("repairs/js/voice-assistant.js"))
        self.assertIsNotNone(finders.find("repairs/css/voice-assistant.css"))

    def test_voice_script_uses_persian_locale_and_confirmation_gate(self):
        script_path = Path(finders.find("repairs/js/voice-assistant.js"))
        source = script_path.read_text(encoding="utf-8")

        self.assertIn("recognition.lang = 'fa-IR'", source)
        self.assertIn("stageAction('ثبت فرم فعلی'", source)
        self.assertIn("این فرم حساس یا تخریبی است", source)
        self.assertIn("window.IranFixitVoiceAssistant", source)
