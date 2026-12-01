from decimal import Decimal
from datetime import date

from django.contrib.auth.models import User
from django.http import Http404
from django.test import RequestFactory, TestCase

from billing.models import Invoice
from customers.models import Customer
from devices.models import Device
from repairs.models import Repair, RepairIssueCost, RepairWarranty, WorkshopProfile
from repairs.repair_flow_views import repair_sales_invoice
from saas.context import reset_current_organization_id, set_current_organization_id
from saas.models import Organization


class RepairSalesInvoiceTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="invoice-owner", password="test-pass")
        self.organization = Organization.objects.create(
            name="تعمیرگاه آزمون",
            slug="invoice-workshop",
            schema_name="invoice_workshop",
            status="active",
            owner=self.owner,
        )
        self.customer = Customer.all_objects.create(
            organization=self.organization,
            name="مشتری آزمون",
            phone="09120000000",
        )
        self.device = Device.all_objects.create(
            organization=self.organization,
            customer=self.customer,
            brand="SAMSUNG",
            model="A55",
            imei="350000000000006",
        )
        self.repair = Repair.all_objects.create(
            organization=self.organization,
            device=self.device,
            problem="تعویض نمایشگر",
            status="delivered",
            repair_result="success",
        )
        self.invoice = Invoice.all_objects.create(
            organization=self.organization,
            repair=self.repair,
            total_cost=Decimal("1500000"),
            discount_amount=Decimal("100000"),
            deposit_amount=Decimal("400000"),
            paid_amount=Decimal("1000000"),
            is_paid=True,
        )
        RepairIssueCost.all_objects.create(
            organization=self.organization,
            repair=self.repair,
            title="تعویض نمایشگر",
            part_name="LCD A55",
            part_quality="original",
            part_buy_price=Decimal("900000"),
            part_profit=Decimal("100000"),
            technician_fee=Decimal("250000"),
            shop_profit=Decimal("200000"),
            extra_cost=Decimal("50000"),
            is_done=True,
        )
        WorkshopProfile.all_objects.create(
            organization=self.organization,
            name="تعمیرگاه آزمون",
            brand_name="آزمون موبایل",
            invoice_footer="شرایط فاکتور آزمون",
        )

    def _request(self, suffix=""):
        request = RequestFactory().get(f"/repairs/{self.repair.id}/sales-invoice/{suffix}")
        request.user = self.owner
        request.organization = self.organization
        return request

    def test_sales_invoice_uses_final_accounting_invoice_and_workshop_header(self):
        token = set_current_organization_id(self.organization.pk)
        try:
            response = repair_sales_invoice(self._request(), self.repair.pk)
        finally:
            reset_current_organization_id(token)

        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("فاکتور فروش و خدمات", html)
        self.assertIn("آزمون موبایل", html)
        self.assertIn("LCD A55", html)
        self.assertIn("۱,۵۰۰,۰۰۰", html)
        self.assertIn("تسویه‌شده", html)
        self.assertIn('data-paper-size="a4"', html)
        self.assertIn('data-paper-size="a5"', html)
        self.assertIn("data-print-invoice", html)
        self.assertNotIn('onclick="window.print()', html)

    def test_sales_invoice_is_not_available_before_delivery(self):
        Repair.all_objects.filter(pk=self.repair.pk).update(status="done")
        token = set_current_organization_id(self.organization.pk)
        try:
            with self.assertRaises(Http404):
                repair_sales_invoice(self._request(), self.repair.pk)
        finally:
            reset_current_organization_id(token)

    def test_sales_invoice_prints_the_repair_warranty_when_one_was_issued(self):
        RepairWarranty.all_objects.create(
            organization=self.organization,
            repair=self.repair,
            code="WR-INVOICE-001",
            status="active",
            start_date=date(2026, 11, 1),
            end_date=date(2026, 12, 1),
            covered_items="تعویض نمایشگر",
            terms_snapshot="ضمانت تعمیر برای قطعه ثبت‌شده معتبر است.",
        )
        token = set_current_organization_id(self.organization.pk)
        try:
            response = repair_sales_invoice(self._request(), self.repair.pk)
        finally:
            reset_current_organization_id(token)

        html = response.content.decode("utf-8")
        self.assertIn("WR-INVOICE-001", html)
        self.assertIn("تعویض نمایشگر", html)
        self.assertIn("ضمانت تعمیر", html)
