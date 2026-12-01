from datetime import date
from decimal import Decimal

import jdatetime
from django.core.exceptions import ValidationError
from django.test import TestCase

from billing.date_utils import parse_accounting_date
from billing.models import BankAccount, CheckBook, FinancialTransaction, FiscalYear, InventoryInvoice, PettyCashFund
from billing.services.balances import _iran_phone_variants
from saas.context import reset_current_organization_id, set_current_organization_id
from saas.models import Organization


class V301AccountingPatchTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name="V301 accounting test",
            slug="v301-accounting-test",
            schema_name="v301_accounting_test",
            status="active",
        )
        self.org_token = set_current_organization_id(self.organization.pk)

    def tearDown(self):
        reset_current_organization_id(self.org_token)

    def test_jalali_document_date_becomes_real_transaction_date(self):
        jalali = "۱۴۰۵/۰۶/۰۹"
        expected = jdatetime.date(1405, 6, 9).togregorian()
        self.assertEqual(parse_accounting_date(jalali), expected)
        tx = FinancialTransaction.all_objects.create(
            organization=self.organization,
            kind="receipt",
            method="cash",
            amount=Decimal("100"),
            document_date=jalali,
        )
        self.assertEqual(tx.transaction_date, expected)

    def test_closed_fiscal_period_rejects_backdated_transaction(self):
        FiscalYear.all_objects.create(
            organization=self.organization,
            title="closed",
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
            status="closed",
        )
        with self.assertRaises(ValidationError):
            FinancialTransaction.all_objects.create(
                organization=self.organization,
                kind="receipt",
                method="cash",
                amount=Decimal("100"),
                transaction_date=date(2026, 5, 1),
            )

    def test_petty_charge_moves_money_from_bank_to_petty(self):
        bank = BankAccount.all_objects.create(
            organization=self.organization,
            name="source bank",
            opening_balance=Decimal("1000"),
        )
        petty = PettyCashFund.all_objects.create(
            organization=self.organization,
            title="petty",
            opening_balance=Decimal("100"),
        )
        FinancialTransaction.all_objects.create(
            organization=self.organization,
            kind="petty_in",
            method="transfer",
            amount=Decimal("250"),
            bank=bank,
            petty_cash=petty,
        )
        bank.refresh_from_db()
        petty.refresh_from_db()
        self.assertEqual(bank.current_balance, Decimal("750"))
        self.assertEqual(petty.current_balance, Decimal("350"))

    def test_cash_with_bank_and_transfer_without_bank_are_rejected(self):
        bank = BankAccount.all_objects.create(organization=self.organization, name="bank")
        with self.assertRaises(ValidationError):
            FinancialTransaction.all_objects.create(
                organization=self.organization,
                kind="payment",
                method="cash",
                amount=Decimal("10"),
                bank=bank,
            )
        with self.assertRaises(ValidationError):
            FinancialTransaction.all_objects.create(
                organization=self.organization,
                kind="payment",
                method="transfer",
                amount=Decimal("10"),
            )

    def test_checkbook_rejects_inactive_bank(self):
        bank = BankAccount.all_objects.create(organization=self.organization, name="inactive", is_active=False)
        with self.assertRaises(ValidationError):
            CheckBook.all_objects.create(
                organization=self.organization,
                bank=bank,
                title="checkbook",
                start_number="100",
                end_number="110",
                next_number="100",
            )

    def test_inventory_invoice_uses_document_transaction_date(self):
        jalali = "1405/06/09"
        expected = jdatetime.date(1405, 6, 9).togregorian()
        invoice = InventoryInvoice.all_objects.create(
            organization=self.organization,
            document_type="purchase",
            document_date=jalali,
            total_amount=Decimal("100"),
        )
        self.assertEqual(invoice.transaction_date, expected)

    def test_iranian_phone_variants_cover_legacy_formats(self):
        expected = {"09123456789", "9123456789", "989123456789", "00989123456789"}
        self.assertTrue(expected.issubset(_iran_phone_variants("+98 912-345-6789")))
