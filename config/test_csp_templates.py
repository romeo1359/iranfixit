from html.parser import HTMLParser
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class InlineScriptNonceScanner(HTMLParser):
    def __init__(self):
        super().__init__()
        self.violations = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "script":
            return
        attributes = {name.lower(): value for name, value in attrs}
        if "src" not in attributes and not attributes.get("nonce"):
            self.violations.append(self.getpos()[0])


class CspTemplateTests(SimpleTestCase):
    def test_inline_scripts_have_a_csp_nonce(self):
        template_root = Path(settings.BASE_DIR) / "templates"
        violations = []

        for template_path in template_root.rglob("*.html"):
            scanner = InlineScriptNonceScanner()
            scanner.feed(template_path.read_text(encoding="utf-8"))
            violations.extend(
                f"{template_path.relative_to(template_root)}:{line}"
                for line in scanner.violations
            )

        self.assertEqual(
            violations,
            [],
            "Inline script blocks must carry the request CSP nonce; "
            "move code to a same-origin static JS file if a nonce is not practical.",
        )
