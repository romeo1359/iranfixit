from django.test import SimpleTestCase
from django.template.loader import get_template

from repairs.part_chat import PART_MARKET_MEMBER_ROLES
from repairs.parts_views import LEGACY_MARKET_TRADE_ACTIONS
from repairs.security import CAPABILITIES


class PartMarketPolicyTests(SimpleTestCase):
    def test_marketplace_is_not_available_to_technicians(self):
        self.assertNotIn("parts_market", CAPABILITIES["technician"])
        self.assertIn("parts_market", CAPABILITIES["manager"])
        self.assertIn("parts_market", CAPABILITIES["reception"])

    def test_chat_recipients_are_limited_to_market_roles(self):
        self.assertEqual(set(PART_MARKET_MEMBER_ROLES), {"owner", "admin", "manager", "reception"})
        self.assertNotIn("technician", PART_MARKET_MEMBER_ROLES)
        self.assertNotIn("accountant", PART_MARKET_MEMBER_ROLES)

    def test_legacy_trade_writes_are_explicitly_disabled(self):
        self.assertTrue({
            "offer_payment_report", "offer_payment_confirm", "seller_offer_dispatch",
            "return_supplier_decision", "request_fulfilled", "return_workshop_complete",
            "offer_delivered", "offer_returned",
        }.issubset(LEGACY_MARKET_TRADE_ACTIONS))

    def test_marketplace_templates_compile(self):
        for template_name in (
            "repairs/parts_market_workshop.html",
            "repairs/parts_market_seller.html",
            "repairs/partials/part_request_seller_card.html",
        ):
            with self.subTest(template=template_name):
                get_template(template_name)
