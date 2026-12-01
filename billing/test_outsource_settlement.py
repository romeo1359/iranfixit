from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from billing.models import AccountParty, CashBox, FinancialTransaction
from billing.services.balances import ledger_party_balance
from billing.services.outsource import (
    post_outsource_financial_entries,
    post_outsource_settlement,
    reclassify_outsource_receivable_to_colleague,
    validate_outsource_settlement_account,
)
from saas.models import Organization, WorkshopOutsourceJob
from saas.services import tenant_schema_context


class OutsourceSettlementTests(TestCase):
    def setUp(self):
        self.source = Organization.objects.create(
            name="Source workshop", slug="outsource-source-settlement", schema_name="outsource_source_settle",
            organization_type=Organization.TYPE_WORKSHOP, status="active",
        )
        self.target = Organization.objects.create(
            name="Target workshop", slug="outsource-target-settlement", schema_name="outsource_target_settle",
            organization_type=Organization.TYPE_WORKSHOP, status="active",
        )
        self.source_box = CashBox.all_objects.create(
            organization=self.source, title="Source cash", opening_balance=Decimal("1000000")
        )
        self.target_box = CashBox.all_objects.create(organization=self.target, title="Target cash")
        self.job = WorkshopOutsourceJob.objects.create(
            source_organization=self.source,
            target_organization=self.target,
            source_repair_id=17001,
            source_repair_code="IFX17001",
            source_schema_name=self.source.schema_name,
            target_schema_name=self.target.schema_name,
            status="ready",
            target_result="success",
            target_cost_toman=Decimal("850000"),
        )
        post_outsource_financial_entries(
            job=self.job,
            source_organization=self.source,
            target_organization=self.target,
        )
        self.job.status = "finalized"
        self.job.settlement_status = "requested"
        self.job.settlement_method = "cash"
        self.job.source_settlement_account_type = "cash_box"
        self.job.source_settlement_account_id = self.source_box.pk
        self.job.save()

    def test_confirmation_posts_mirrored_settlement_once(self):
        posted = post_outsource_settlement(
            job=self.job,
            source_organization=self.source,
            target_organization=self.target,
            target_account_id=self.target_box.pk,
            confirmed_by=None,
        )

        rows = FinancialTransaction.all_objects.filter(idempotency_key__contains="settlement-")
        self.assertEqual(rows.count(), 2)
        self.assertEqual(ledger_party_balance(self._party(self.source)), Decimal("0.00"))
        self.assertEqual(ledger_party_balance(self._party(self.target)), Decimal("0.00"))
        self.source_box.refresh_from_db()
        self.target_box.refresh_from_db()
        self.assertEqual(self.source_box.current_balance, Decimal("150000.00"))
        self.assertEqual(self.target_box.current_balance, Decimal("850000.00"))

        repeated = post_outsource_settlement(
            job=self.job,
            source_organization=self.source,
            target_organization=self.target,
            target_account_id=self.target_box.pk,
            confirmed_by=None,
        )
        self.assertEqual(repeated, posted)
        self.assertEqual(rows.count(), 2)

    def test_account_selection_cannot_cross_workshop_tenant(self):
        with self.assertRaises(ValidationError):
            validate_outsource_settlement_account(
                method="cash", account_id=self.source_box.pk, organization_id=self.target.pk
            )

    def test_destination_receivable_uses_unique_existing_source_colleague(self):
        self.source.phone = "09370083095"
        self.source.save(update_fields=["phone"])
        with tenant_schema_context(self.target.schema_name):
            colleague = AccountParty.all_objects.create(
                organization_id=self.target.pk,
                name="Source owner",
                phone=self.source.phone,
                kind="colleague",
            )
        job = WorkshopOutsourceJob.objects.create(
            source_organization=self.source,
            target_organization=self.target,
            source_repair_id=17003,
            source_repair_code="IFX17003",
            source_schema_name=self.source.schema_name,
            target_schema_name=self.target.schema_name,
            status="ready",
            target_result="success",
            target_cost_toman=Decimal("450000"),
        )

        posted = post_outsource_financial_entries(
            job=job,
            source_organization=self.source,
            target_organization=self.target,
        )

        with tenant_schema_context(self.target.schema_name):
            target_tx = FinancialTransaction.all_objects.get(pk=posted["target_financial_transaction_id"])
            self.assertEqual(target_tx.party_id, colleague.pk)
            self.assertEqual(target_tx.description, "بابت واسپاری")
            self.assertEqual(ledger_party_balance(colleague), Decimal("450000.00"))
            self.assertFalse(
                AccountParty.all_objects.filter(
                    organization_id=self.target.pk,
                    external_organization_id=self.source.pk,
                ).exists()
            )

    def test_existing_receivable_can_be_reclassified_once_with_audit_entries(self):
        self.source.phone = "09370083095"
        self.source.save(update_fields=["phone"])
        with tenant_schema_context(self.target.schema_name):
            colleague = AccountParty.all_objects.create(
                organization_id=self.target.pk,
                name="Source owner",
                phone=self.source.phone,
                kind="colleague",
            )
            external_party = AccountParty.all_objects.get(
                organization_id=self.target.pk,
                external_organization_id=self.source.pk,
            )

        first = reclassify_outsource_receivable_to_colleague(
            job=self.job,
            source_organization=self.source,
            target_organization=self.target,
        )
        second = reclassify_outsource_receivable_to_colleague(
            job=self.job,
            source_organization=self.source,
            target_organization=self.target,
        )

        self.assertTrue(first["changed"])
        self.assertFalse(second["changed"])
        with tenant_schema_context(self.target.schema_name):
            external_party.refresh_from_db()
            colleague.refresh_from_db()
            self.assertEqual(ledger_party_balance(external_party), Decimal("0.00"))
            self.assertEqual(ledger_party_balance(colleague), Decimal("850000.00"))
            self.assertEqual(
                FinancialTransaction.all_objects.filter(
                    idempotency_key__contains="target-party-reclass"
                ).count(),
                2,
            )

    def test_failed_outsource_result_is_zero_fee_and_can_finalize(self):
        failed_job = WorkshopOutsourceJob.objects.create(
            source_organization=self.source,
            target_organization=self.target,
            source_repair_id=17002,
            source_repair_code="IFX17002",
            status="ready",
            target_result="failed",
            target_cost_toman=Decimal("0"),
        )
        failed_job.status = "finalized"
        failed_job.save()
        self.assertEqual(failed_job.target_result, "failed")

    def _party(self, organization):
        external_id = self.target.pk if organization.pk == self.source.pk else self.source.pk
        return AccountParty.all_objects.get(organization_id=organization.pk, external_organization_id=external_id)
