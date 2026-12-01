from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from billing.models import BankAccount, CashBox, CashBoxReconciliation, FinancialTransaction, FiscalYear, Invoice
from billing.services.balances import ledger_cash_balance
from billing.services.ledger import post_financial_transaction
from customers.models import Customer
from devices.models import Device
from repairs.models import Repair
from saas.context import reset_current_organization_id, set_current_organization_id
from saas.models import Organization


class V310CashBoxAndDepositTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name="V310 architecture test",
            slug="v310-architecture-test",
            schema_name="v310_architecture_test",
            status="active",
        )
        self.org_token = set_current_organization_id(self.organization.pk)
        FiscalYear.all_objects.create(
            organization=self.organization,
            title="open",
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
            status="open",
        )

    def tearDown(self):
        reset_current_organization_id(self.org_token)

    def test_bank_to_cash_transfer_is_internal_and_moves_both_balances(self):
        bank = BankAccount.all_objects.create(
            organization=self.organization,
            name="bank",
            opening_balance=Decimal("1000"),
        )
        box = CashBox.all_objects.create(
            organization=self.organization,
            title="main",
            opening_balance=Decimal("100"),
            is_default=True,
        )
        FinancialTransaction.all_objects.create(
            organization=self.organization,
            kind="cash_withdrawal",
            method="transfer",
            amount=Decimal("250"),
            bank=bank,
            cash_box=box,
            transaction_date=date(2026, 8, 31),
        )
        bank.refresh_from_db()
        box.refresh_from_db()
        self.assertEqual(bank.current_balance, Decimal("750"))
        self.assertEqual(box.current_balance, Decimal("350"))

    def test_cash_outflow_and_edit_cannot_make_physical_box_negative(self):
        box = CashBox.all_objects.create(
            organization=self.organization,
            title="main",
            opening_balance=Decimal("100"),
            is_default=True,
        )
        tx = FinancialTransaction.all_objects.create(
            organization=self.organization,
            kind="expense",
            method="cash",
            amount=Decimal("80"),
            cash_box=box,
            transaction_date=date(2026, 8, 31),
        )
        with self.assertRaises(ValidationError):
            FinancialTransaction.all_objects.create(
                organization=self.organization,
                kind="expense",
                method="cash",
                amount=Decimal("30"),
                cash_box=box,
                transaction_date=date(2026, 8, 31),
            )
        tx.amount = Decimal("120")
        with self.assertRaises(ValidationError):
            tx.save()

    def test_reconciliation_adjustment_preserves_audit_and_sets_ledger_balance(self):
        box = CashBox.all_objects.create(
            organization=self.organization,
            title="main",
            opening_balance=Decimal("100"),
            is_default=True,
        )
        rec = CashBoxReconciliation.all_objects.create(
            organization=self.organization,
            cash_box=box,
            counted_balance=Decimal("95"),
            reconciliation_date=date(2026, 8, 31),
            adjustment_applied=True,
            note="count",
        )
        self.assertEqual(rec.expected_balance, Decimal("100"))
        self.assertEqual(rec.difference, Decimal("-5"))
        self.assertEqual(ledger_cash_balance(box), Decimal("95"))
        with self.assertRaises(ValidationError):
            rec.delete()

    def test_negative_physical_opening_and_count_are_rejected(self):
        with self.assertRaises(ValidationError):
            CashBox.all_objects.create(
                organization=self.organization,
                title="bad",
                opening_balance=Decimal("-1"),
            )
        box = CashBox.all_objects.create(
            organization=self.organization,
            title="main",
            opening_balance=Decimal("0"),
            is_default=True,
        )
        with self.assertRaises(ValidationError):
            CashBoxReconciliation.all_objects.create(
                organization=self.organization,
                cash_box=box,
                counted_balance=Decimal("-1"),
                reconciliation_date=date(2026, 8, 31),
            )

    def test_intake_deposit_has_one_idempotent_ledger_row_and_invoice_link(self):
        customer = Customer.all_objects.create(
            organization=self.organization,
            name="customer",
            phone="09120000000",
        )
        device = Device.all_objects.create(
            organization=self.organization,
            customer=customer,
            device_type="mobile",
            brand="test",
            model="test",
        )
        repair = Repair.all_objects.create(
            organization=self.organization,
            device=device,
            problem="test",
            status="repairing",
        )
        invoice = Invoice.all_objects.create(
            organization=self.organization,
            repair=repair,
            total_cost=Decimal("0"),
            deposit_amount=Decimal("120"),
        )
        box = CashBox.all_objects.create(
            organization=self.organization,
            title="main",
            opening_balance=Decimal("0"),
            is_default=True,
        )
        tx1, created1 = post_financial_transaction(
            organization=self.organization,
            idempotency_key=f"intake-deposit:{repair.pk}",
            kind="receipt",
            method="cash",
            amount=Decimal("120"),
            cash_box=box,
            invoice=invoice,
            transaction_date=date(2026, 8, 31),
        )
        tx2, created2 = post_financial_transaction(
            organization=self.organization,
            idempotency_key=f"intake-deposit:{repair.pk}",
            kind="receipt",
            method="cash",
            amount=Decimal("120"),
            cash_box=box,
            invoice=invoice,
            transaction_date=date(2026, 8, 31),
        )
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertEqual(tx1.pk, tx2.pk)
        invoice.deposit_transaction = tx1
        invoice.save(update_fields=["deposit_transaction"])
        invoice.refresh_from_db()
        self.assertEqual(invoice.deposit_transaction_id, tx1.pk)
        self.assertEqual(FinancialTransaction.all_objects.filter(idempotency_key=f"intake-deposit:{repair.pk}").count(), 1)
