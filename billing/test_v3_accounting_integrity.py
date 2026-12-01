from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase

from billing.models import BankAccount, FinancialTransaction, FiscalYear, Invoice
from billing.services.ledger import delete_financial_transactions_safely
from billing.views import inventory_part_search
from customers.models import Customer
from devices.models import Device
from repairs.models import Repair
from saas.context import reset_current_organization_id, set_current_organization_id
from saas.models import Organization, OrganizationMembership


class V3FinancialAuthorizationTests(TestCase):
    def test_inventory_finance_api_rejects_non_financial_member(self):
        user = get_user_model().objects.create_user(username="v3-technician", password="test-only-password")
        organization = Organization.objects.create(
            name="V3 permission test",
            slug="v3-permission-test",
            schema_name="v3_permission_test",
            status="active",
        )
        OrganizationMembership.objects.create(
            organization=organization,
            user=user,
            role="technician",
            status="active",
        )
        request = RequestFactory().get("/billing/api/inventory/search/")
        request.user = user
        request.organization = organization

        response = inventory_part_search(request)

        self.assertEqual(response.status_code, 403)


class V3AccountingInvariantTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name="V3 accounting test",
            slug="v3-accounting-test",
            schema_name="v3_accounting_test",
            status="active",
        )
        self.org_token = set_current_organization_id(self.organization.pk)

    def tearDown(self):
        reset_current_organization_id(self.org_token)

    def test_financial_transaction_rejects_non_positive_amount(self):
        with self.assertRaises(ValidationError):
            FinancialTransaction.all_objects.create(
                organization=self.organization,
                kind="receipt",
                method="cash",
                amount=Decimal("0"),
            )

    def test_financial_transaction_rejects_invalid_method(self):
        with self.assertRaises(ValidationError):
            FinancialTransaction.all_objects.create(
                organization=self.organization,
                kind="receipt",
                method="forged-method",
                amount=Decimal("100"),
            )

    def test_petty_transaction_requires_fund(self):
        with self.assertRaises(ValidationError):
            FinancialTransaction.all_objects.create(
                organization=self.organization,
                kind="petty_out",
                method="cash",
                amount=Decimal("100"),
            )

    def test_fiscal_years_cannot_overlap(self):
        FiscalYear.all_objects.create(
            organization=self.organization,
            title="FY A",
            start_date="2026-01-01",
            end_date="2026-06-30",
            status="closed",
        )
        with self.assertRaises(ValidationError):
            FiscalYear.all_objects.create(
                organization=self.organization,
                title="FY B",
                start_date="2026-06-01",
                end_date="2026-12-31",
                status="closed",
            )

    def test_invoice_credit_amount_tracks_current_outstanding(self):
        customer = Customer.all_objects.create(
            organization=self.organization,
            name="V3 customer",
            phone="09120000123",
        )
        device = Device.all_objects.create(
            organization=self.organization,
            customer=customer,
            brand="Test",
            model="Device",
        )
        repair = Repair.all_objects.create(
            organization=self.organization,
            device=device,
            problem="Accounting invariant",
        )
        invoice = Invoice.all_objects.create(
            organization=self.organization,
            repair=repair,
            total_cost=Decimal("1000"),
            discount_amount=Decimal("100"),
            deposit_amount=Decimal("200"),
            paid_amount=Decimal("300"),
            credit_amount=Decimal("999999"),
            is_paid=False,
        )

        self.assertEqual(invoice.credit_amount, Decimal("400"))

    def test_safe_ledger_delete_reverses_derived_bank_balance(self):
        bank = BankAccount.all_objects.create(
            organization=self.organization,
            name="V3 bank",
            opening_balance=Decimal("1000"),
        )
        tx = FinancialTransaction.all_objects.create(
            organization=self.organization,
            kind="receipt",
            method="transfer",
            amount=Decimal("250"),
            bank=bank,
        )
        bank.refresh_from_db()
        self.assertEqual(bank.current_balance, Decimal("1250"))

        delete_financial_transactions_safely(
            FinancialTransaction.all_objects.filter(pk=tx.pk)
        )

        bank.refresh_from_db()
        self.assertEqual(bank.current_balance, Decimal("1000"))
