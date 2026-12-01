from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from billing.models import AccountParty, FinancialTransaction, Invoice, PaymentGatewaySetting
from billing.personal_payment_views import _absolute_payment_callback_url
from billing.services.balances import ledger_party_balance, rebuild_balance_object, sync_invoice_balance
from customers.models import Customer
from devices.models import Device
from repairs.models import Repair
from repairs.people_views import people_statement
from saas.context import reset_current_organization_id, set_current_organization_id
from saas.models import Organization


class PersonalPaymentCallbackUrlTests(SimpleTestCase):
    @override_settings(
        PAYMENT_PUBLIC_SITE_URL="https://pay.iranfixit.ir/",
        PUBLIC_SITE_URL="https://iranfixit.ir",
    )
    def test_personal_payment_uses_dedicated_payment_host(self):
        request = RequestFactory().get("/pay/example/")
        self.assertEqual(
            _absolute_payment_callback_url(request, "/payment/personal/callback/abc/"),
            "https://pay.iranfixit.ir/payment/personal/callback/abc/",
        )

    @override_settings(PAYMENT_PUBLIC_SITE_URL="", PUBLIC_SITE_URL="")
    def test_personal_payment_falls_back_to_request_origin(self):
        request = RequestFactory().get("/pay/example/", HTTP_HOST="localhost")
        self.assertEqual(
            _absolute_payment_callback_url(request, "/payment/personal/callback/abc/"),
            "http://localhost/payment/personal/callback/abc/",
        )


class PlatformPaymentGatewayTests(TestCase):
    def test_platform_active_list_returns_only_configured_active_rows(self):
        PaymentGatewaySetting.all_objects.update_or_create(
            gateway="zarinpal",
            organization=None,
            defaults={
                "merchant_id": "ed904fef-61ee-46e3-8f22-0b62bcc6a8ba",
                "is_active": True,
                "is_default": True,
            },
        )
        PaymentGatewaySetting.all_objects.update_or_create(
            gateway="zibal",
            organization=None,
            defaults={"is_active": True},
        )
        rows = PaymentGatewaySetting.platform_active_list(["zarinpal", "zibal"])
        self.assertEqual([row.gateway for row in rows], ["zarinpal"])
        self.assertEqual(PaymentGatewaySetting.platform_active_one().gateway, "zarinpal")


class AuthoritativeDispositionBalanceTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name="Balance test",
            slug="balance-test",
            schema_name="balance_test",
            status="active",
        )
        self.party = AccountParty.all_objects.create(
            organization=self.organization,
            name="Reviewed colleague",
            phone="09120000001",
            kind="colleague",
        )

    def test_rebuild_does_not_resurrect_pre_review_ledger_debt(self):
        FinancialTransaction.all_objects.create(
            organization=self.organization,
            party=self.party,
            kind="party_debt",
            amount=Decimal("250000"),
        )
        AccountParty.all_objects.filter(pk=self.party.pk).update(
            current_balance=Decimal("0"),
            opening_balance=Decimal("0"),
            balance_is_initialized=True,
            ledger_only=True,
        )
        self.party.refresh_from_db()

        self.assertEqual(ledger_party_balance(self.party), Decimal("0"))
        self.assertEqual(rebuild_balance_object(self.party), Decimal("0"))
        self.party.refresh_from_db()
        self.assertEqual(self.party.current_balance, Decimal("0"))

    def test_old_invoice_delta_is_ignored_for_reviewed_party(self):
        AccountParty.all_objects.filter(pk=self.party.pk).update(
            current_balance=Decimal("0"),
            balance_is_initialized=True,
            ledger_only=True,
        )
        invoice = SimpleNamespace(
            total_cost=Decimal("250000"),
            discount_amount=Decimal("0"),
            deposit_amount=Decimal("0"),
            paid_amount=Decimal("0"),
            is_paid=False,
            repair=SimpleNamespace(
                device=SimpleNamespace(customer=SimpleNamespace(phone=self.party.phone))
            ),
        )
        with patch("billing.services.balances._apply_delta") as apply_delta:
            sync_invoice_balance(invoice, previous_open_amount=Decimal("0"), previous_phone=self.party.phone)
        apply_delta.assert_not_called()

    def test_new_invoice_linked_party_debt_updates_reviewed_party(self):
        customer = Customer.all_objects.create(
            organization=self.organization,
            name="Reviewed colleague",
            phone=self.party.phone,
            is_colleague=True,
        )
        device = Device.all_objects.create(
            organization=self.organization, customer=customer, brand="Samsung", model="A55"
        )
        repair = Repair.all_objects.create(
            organization=self.organization, device=device, problem="New repair", status="delivered"
        )
        AccountParty.all_objects.filter(pk=self.party.pk).update(
            current_balance=Decimal("0"), balance_is_initialized=True, ledger_only=True
        )
        invoice = Invoice.all_objects.create(
            organization=self.organization, repair=repair, total_cost=Decimal("450000"), is_paid=False
        )

        FinancialTransaction.all_objects.create(
            organization=self.organization,
            party=self.party,
            invoice=invoice,
            kind="party_debt",
            amount=Decimal("450000"),
        )

        self.party.refresh_from_db()
        self.assertEqual(self.party.current_balance, Decimal("450000"))

    def test_person_statement_uses_reviewed_balance_not_old_open_invoice(self):
        customer = Customer.all_objects.create(
            organization=self.organization,
            name="Reviewed colleague",
            phone=self.party.phone,
            is_colleague=True,
        )
        device = Device.all_objects.create(
            organization=self.organization,
            customer=customer,
            brand="Samsung",
            model="A55",
        )
        repair = Repair.all_objects.create(
            organization=self.organization,
            device=device,
            problem="Old imported repair",
            status="delivered",
        )
        AccountParty.all_objects.filter(pk=self.party.pk).update(
            current_balance=Decimal("0"),
            opening_balance=Decimal("0"),
            balance_is_initialized=True,
            ledger_only=True,
        )
        Invoice.all_objects.create(
            organization=self.organization,
            repair=repair,
            total_cost=Decimal("250000"),
            is_paid=False,
        )

        request = RequestFactory().get(f"/people/customer/{customer.pk}/statement/")
        token = set_current_organization_id(self.organization.pk)
        try:
            with patch("repairs.people_views.render", side_effect=lambda _request, _template, context: context):
                context = people_statement(request, "customer", customer.pk)
        finally:
            reset_current_organization_id(token)

        self.assertTrue(context["balance_is_authoritative"])
        self.assertEqual(context["current_debt"], Decimal("0"))
        self.assertEqual(context["closing_balance"], Decimal("0"))
        self.assertEqual(context["invoices"].count(), 1)
