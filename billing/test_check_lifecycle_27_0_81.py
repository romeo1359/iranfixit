from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from billing.models import AccountParty, BankAccount, CheckBook
from billing.services.balances import transaction_balance_contribution
from billing.services.checks import bounce_check, clear_check, issue_check, receive_check, spend_received_check
from saas.context import reset_current_organization_id, set_current_organization_id
from saas.models import Organization


class PartyContributionTests(TestCase):
    def test_cash_purchase_and_sale_do_not_create_party_debt(self):
        self.assertEqual(transaction_balance_contribution({"kind": "purchase", "method": "card", "amount": 100, "party_id": 1, "invoice_id": None})[(AccountParty, 1)], Decimal("0"))
        self.assertEqual(transaction_balance_contribution({"kind": "sale", "method": "gateway", "amount": 100, "party_id": 1, "invoice_id": None})[(AccountParty, 1)], Decimal("0"))
        self.assertEqual(transaction_balance_contribution({"kind": "purchase", "method": "credit", "amount": 100, "party_id": 1, "invoice_id": None})[(AccountParty, 1)], Decimal("-100"))
        self.assertEqual(transaction_balance_contribution({"kind": "sale", "method": "credit", "amount": 100, "party_id": 1, "invoice_id": None})[(AccountParty, 1)], Decimal("100"))


class CheckLifecycleTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Check Test", slug="check-test", schema_name="check_test", status="active")
        self.token = set_current_organization_id(self.org.pk)
        self.bank = BankAccount.all_objects.create(organization=self.org, name="Bank", opening_balance=Decimal("1000"))
        self.book = CheckBook.all_objects.create(organization=self.org, bank=self.bank, title="Book", next_number="100")
        self.customer = AccountParty.all_objects.create(organization=self.org, name="Customer", phone="09120000001", opening_balance=Decimal("100"))
        self.supplier = AccountParty.all_objects.create(organization=self.org, name="Supplier", phone="09120000002", opening_balance=Decimal("-100"))

    def tearDown(self):
        reset_current_organization_id(self.token)

    def test_received_check_moves_bank_only_on_clear(self):
        result = receive_check(party_id=self.customer.pk, number="R1", owner_national_id="1234567890", bank_name="Issuer", amount=100, received_date="1405/06/01", due_date="1405/06/10", recipient_national_id="0000000000", description="invoice")
        self.customer.refresh_from_db(); self.bank.refresh_from_db()
        self.assertEqual(self.customer.current_balance, Decimal("0"))
        self.assertEqual(self.bank.current_balance, Decimal("1000"))
        clear_check(check_id=result.check.pk, cleared_date="1405/06/10", deposit_bank_id=self.bank.pk)
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, Decimal("1100"))

    def test_issued_check_moves_bank_only_on_clear_and_bounce_restores_payable(self):
        result = issue_check(checkbook_id=self.book.pk, party_id=self.supplier.pk, manual_number="", recipient_national_id="1234567890", amount=100, issued_date="1405/06/01", due_date="1405/06/10", issued_reason="purchase")
        self.supplier.refresh_from_db(); self.bank.refresh_from_db()
        self.assertEqual(self.supplier.current_balance, Decimal("0"))
        self.assertEqual(self.bank.current_balance, Decimal("1000"))
        bounce_check(check_id=result.check.pk, returned_date="1405/06/10", reason="insufficient funds")
        self.supplier.refresh_from_db(); self.bank.refresh_from_db()
        self.assertEqual(self.supplier.current_balance, Decimal("-100"))
        self.assertEqual(self.bank.current_balance, Decimal("1000"))

    def test_issued_check_number_cannot_be_reused_in_same_checkbook(self):
        issue_check(
            checkbook_id=self.book.pk,
            party_id=self.supplier.pk,
            manual_number="100",
            recipient_national_id="1234567890",
            amount=100,
            issued_date="1405/06/01",
            due_date="1405/06/10",
            issued_reason="first",
        )
        with self.assertRaises(ValidationError):
            issue_check(
                checkbook_id=self.book.pk,
                party_id=self.supplier.pk,
                manual_number="100",
                recipient_national_id="1234567890",
                amount=100,
                issued_date="1405/06/02",
                due_date="1405/06/11",
                issued_reason="duplicate",
            )

    def test_spent_third_party_check_bounce_restores_both_parties(self):
        received = receive_check(party_id=self.customer.pk, number="R2", owner_national_id="1234567890", bank_name="Issuer", amount=100, received_date="1405/06/01", due_date="1405/06/10", recipient_national_id="0000000000", description="invoice")
        spend_received_check(check_id=received.check.pk, spent_to_id=self.supplier.pk, spent_date="1405/06/02", spent_note="supplier settlement")
        self.customer.refresh_from_db(); self.supplier.refresh_from_db()
        self.assertEqual(self.customer.current_balance, Decimal("0"))
        self.assertEqual(self.supplier.current_balance, Decimal("0"))
        bounce_check(check_id=received.check.pk, returned_date="1405/06/10", reason="returned")
        self.customer.refresh_from_db(); self.supplier.refresh_from_db()
        self.assertEqual(self.customer.current_balance, Decimal("100"))
        self.assertEqual(self.supplier.current_balance, Decimal("-100"))
