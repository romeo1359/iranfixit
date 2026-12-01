from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.utils import timezone

from .models import (
    AccountProfile,
    DiscountCode,
    Organization,
    SaasPurchaseInvoice,
    SubscriptionPlan,
)
from .views import _activate_saas_invoice, commerce_adjustment_from_request


User = get_user_model()
ROOT = Path(__file__).resolve().parents[1]


class CommerceReleaseTests(TestCase):
    def setUp(self):
        self.buyer = User.objects.create_user(username="buyer73", password="x")
        self.referrer = User.objects.create_user(username="referrer73", password="x")
        AccountProfile.objects.create(user=self.buyer, phone="09120000001", status="active")
        AccountProfile.objects.create(user=self.referrer, phone="09120000002", status="active")
        self.organization = Organization.objects.create(
            name="Test workshop 73",
            slug="test-workshop-73",
            schema_name="test_workshop_73",
            owner=self.buyer,
            status="active",
        )
        self.plan = SubscriptionPlan.objects.create(
            name="Annual 73",
            code="annual-73",
            price_toman=Decimal("1000000"),
            duration_months=12,
        )
        self.coupon = DiscountCode.objects.create(
            code="SAVE20",
            discount_type="percent",
            value=20,
            scope="plan",
            starts_at=timezone.now() - timedelta(hours=1),
            ends_at=timezone.now() + timedelta(days=1),
            max_uses=2,
        )

    def test_coupon_and_username_referral_are_snapshotted(self):
        request = RequestFactory().post(
            "/workshop/catalog/",
            {"discount_code": "save20", "referral_code": "referrer73"},
        )
        request.user = self.buyer
        pricing = commerce_adjustment_from_request(
            request, Decimal("1000000"), "plan", self.organization
        )
        self.assertEqual(pricing["discount_amount_toman"], Decimal("200000"))
        self.assertEqual(pricing["amount_toman"], Decimal("800000"))
        self.assertEqual(pricing["referral_user"], self.referrer)
        self.assertEqual(pricing["referral_reward_toman"], Decimal("80000"))

    def test_settlement_credits_coupon_and_referrer_only_once(self):
        invoice = SaasPurchaseInvoice.objects.create(
            organization=self.organization,
            plan=self.plan,
            kind="annual_panel",
            title="Annual purchase",
            subtotal_toman=Decimal("1000000"),
            amount_toman=Decimal("800000"),
            discount_code=self.coupon,
            discount_amount_toman=Decimal("200000"),
            referral_user=self.referrer,
            referral_reward_toman=Decimal("80000"),
            purchased_by=self.buyer,
        )
        _activate_saas_invoice(invoice, paid_by=self.buyer)
        invoice.refresh_from_db()
        _activate_saas_invoice(invoice, paid_by=self.buyer)
        self.coupon.refresh_from_db()
        referrer_profile = AccountProfile.objects.get(user=self.referrer)
        self.assertEqual(self.coupon.use_count, 1)
        self.assertEqual(referrer_profile.referral_balance_toman, Decimal("80000"))
        self.assertIsNotNone(invoice.discount_redeemed_at)
        self.assertIsNotNone(invoice.referral_reward_credited_at)


class InterfaceReleaseTests(TestCase):
    def test_legacy_review_import_is_explicit(self):
        source = (ROOT / "repairs" / "people_views.py").read_text(encoding="utf-8")
        self.assertIn("from .legacy_import_models import LegacyImportMapping", source)

    def test_delivery_imei_is_optional_and_keeps_intake_identity(self):
        template = (ROOT / "templates" / "repairs" / "deliver.html").read_text(encoding="utf-8")
        self.assertIn("ورود IMEI برای تحویل الزامی نیست", template)
        self.assertNotIn('name="delivery_imei" value="{{ payment_defaults.delivery_imei }}" inputmode="numeric" autocomplete="off" maxlength="20" placeholder="۱۵ رقم؛ تایپ یا بارکدخوان" required', template)

    def test_public_directory_hides_exact_address(self):
        directory = (ROOT / "templates" / "public_technician_search.html").read_text(encoding="utf-8")
        detail = (ROOT / "templates" / "public_workshop_detail.html").read_text(encoding="utf-8")
        self.assertNotIn("row.organization.address", directory)
        self.assertNotIn("organization.address", detail)
        self.assertIn("profile.about_workshop", detail)

    def test_a5_receipt_uses_workshop_images_and_profile_rules(self):
        template = (ROOT / "templates" / "repairs" / "receipt_print.html").read_text(encoding="utf-8")
        sheet = (ROOT / "templates" / "repairs" / "receipt_print_sheet.html").read_text(encoding="utf-8")
        self.assertIn("repairs/receipt_print_sheet.html", template)
        self.assertIn("workshop.logo_image.url", sheet)
        self.assertIn("workshop.cover_image.url", sheet)
        self.assertIn("repairs/receipt_print_sheet.html", template)
        self.assertIn("شرایط و ضوابط پذیرش", sheet)
        self.assertIn("for rule in rules", sheet)

    def test_responsible_technician_is_selectable_per_issue(self):
        template = (ROOT / "templates" / "repairs" / "work.html").read_text(encoding="utf-8")
        self.assertIn('name="item_{{ item.id }}_technician"', template)
        self.assertIn("{% for technician in technicians %}", template)
