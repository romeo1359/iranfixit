"""Read-only, tenant-scoped finance APIs for the native workshop client."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import FieldDoesNotExist
from django.db import connection
from django.db.models import Case, DecimalField, ExpressionWrapper, F, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.views.decorators.cache import never_cache

from billing.models import AccountParty, FinancialTransaction, InventoryInvoice, Invoice
from billing.services.balances import live_financial_invoices
from billing.services.reporting import profit_and_loss_metrics, transaction_reporting_metrics
from config.api_common import ApiError, api_view, require_organization, response
from customers.models import Customer
from repairs.models import InventoryMovement, RepairIssueCost
from repairs.people_views import customer_financial_numbers, party_financial_numbers


def _require_finance_access(request):
    organization = require_organization(request, organization_type="workshop")
    from repairs.security import panel_capabilities_for_user

    capabilities = panel_capabilities_for_user(request.user)
    if not (request.user.is_superuser or capabilities.get("finance") or capabilities.get("reports")):
        raise ApiError("permission_denied", "برای مشاهده اطلاعات مالی دسترسی ندارید.", 403)
    return organization


def _date_param(request, key, default):
    value = (request.GET.get(key) or "").strip()
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ApiError("invalid_date", f"پارامتر {key} باید با قالب YYYY-MM-DD باشد.", 400) from exc


def _metrics(organization_id, date_from, date_to):
    # Use the persisted delivery timestamp as the accrual recognition date.
    # ``Invoice.issued_at`` exists only on newer schema revisions; the test
    # server is still on a compatible schema where delivered_at is canonical.
    # This keeps reporting tenant-scoped and avoids requiring a data migration.
    invoices = Invoice.all_objects.filter(organization_id=organization_id)
    # Older tenant schemas may not yet have the historical-import mapping
    # table. Exclude migrated rows when the table exists; otherwise the live
    # invoice table is the only available source and remains tenant-scoped.
    from repairs.legacy_import_models import LegacyImportMapping

    if LegacyImportMapping._meta.db_table in connection.introspection.table_names():
        invoices = live_financial_invoices(organization_id)
    try:
        Invoice._meta.get_field("issued_at")
        invoices = invoices.filter(issued_at__date__gte=date_from, issued_at__date__lte=date_to)
    except FieldDoesNotExist:
        invoices = invoices.filter(
            repair__delivered_at__date__gte=date_from,
            repair__delivered_at__date__lte=date_to,
        )
    issue_costs = RepairIssueCost.objects.filter(
        repair_id__in=invoices.values_list("repair_id", flat=True)
    )
    transactions = FinancialTransaction.objects.filter(
        organization_id=organization_id,
        transaction_date__gte=date_from,
        transaction_date__lte=date_to,
    )
    # The test server may still run an older tenant schema. In that schema the
    # additive Invoice.issued_at and InventoryMovement.cost_unit_price columns
    # are not present. Keep the mobile dashboard useful without migrating or
    # rewriting financial data: delivered_at is the canonical recognition
    # timestamp there, and avg_buy_price is the existing legacy COGS fallback.
    try:
        InventoryMovement._meta.get_field("cost_unit_price")
    except FieldDoesNotExist:
        return _legacy_schema_metrics(organization_id, date_from, date_to, invoices, transactions), invoices.count()

    return profit_and_loss_metrics(
        organization_id=organization_id,
        date_from=date_from,
        date_to=date_to,
        invoices=invoices,
        issue_costs=issue_costs,
        transactions=transactions,
    ), invoices.count()


def _legacy_schema_metrics(organization_id, date_from, date_to, invoices, transactions):
    money_field = DecimalField(max_digits=24, decimal_places=2)
    zero = Value(Decimal("0"))
    invoice_revenue = invoices.aggregate(
        value=Coalesce(Sum(F("total_cost") - F("discount_amount")), zero, output_field=money_field)
    )["value"] or Decimal("0")
    issue_costs = RepairIssueCost.objects.filter(repair_id__in=invoices.values_list("repair_id", flat=True))
    issue_values = issue_costs.aggregate(
        parts=Coalesce(Sum("part_buy_price"), zero, output_field=money_field),
        technician=Coalesce(Sum("technician_fee"), zero, output_field=money_field),
        extra=Coalesce(Sum("extra_cost"), zero, output_field=money_field),
    )
    docs = InventoryInvoice.all_objects.filter(
        organization_id=organization_id, transaction_date__gte=date_from, transaction_date__lte=date_to
    )
    net_doc = ExpressionWrapper(F("subtotal") - F("discount_amount"), output_field=money_field)
    doc_values = docs.aggregate(
        sales=Coalesce(Sum(net_doc, filter=Q(document_type="sale")), zero, output_field=money_field),
        returns=Coalesce(Sum(net_doc, filter=Q(document_type="sale_return")), zero, output_field=money_field),
    )
    movements = InventoryMovement.all_objects.filter(
        organization_id=organization_id,
        inventory_invoice__transaction_date__gte=date_from,
        inventory_invoice__transaction_date__lte=date_to,
    )
    legacy_cost = ExpressionWrapper(F("quantity") * F("part__avg_buy_price"), output_field=money_field)
    inventory_costs = movements.aggregate(
        sale=Coalesce(Sum(legacy_cost, filter=Q(kind="out", inventory_invoice__document_type="sale")), zero, output_field=money_field),
        return_value=Coalesce(Sum(legacy_cost, filter=Q(kind="return", inventory_invoice__document_type="sale_return")), zero, output_field=money_field),
    )
    manual_moves = InventoryMovement.all_objects.filter(
        organization_id=organization_id, created_at__date__gte=date_from, created_at__date__lte=date_to,
        reference__startswith="manual:",
    )
    decreased_qty = ExpressionWrapper(F("stock_before") - F("stock_after"), output_field=money_field)
    increased_qty = ExpressionWrapper(F("stock_after") - F("stock_before"), output_field=money_field)
    adjustments = manual_moves.aggregate(
        loss=Coalesce(Sum(ExpressionWrapper(decreased_qty * F("part__avg_buy_price"), output_field=money_field), filter=Q(kind="adjust", stock_before__gt=F("stock_after"))), zero, output_field=money_field),
        gain=Coalesce(Sum(ExpressionWrapper(increased_qty * F("part__avg_buy_price"), output_field=money_field), filter=Q(kind="adjust", stock_after__gt=F("stock_before"))), zero, output_field=money_field),
        internal_use=Coalesce(Sum(legacy_cost, filter=Q(kind="use", repair__isnull=True)), zero, output_field=money_field),
    )
    tx = transaction_reporting_metrics(transactions)
    sales = Decimal(doc_values["sales"] or 0)
    returns = Decimal(doc_values["returns"] or 0)
    cogs = Decimal(inventory_costs["sale"] or 0) - Decimal(inventory_costs["return_value"] or 0)
    repair_parts = Decimal(issue_values["parts"] or 0)
    technician = Decimal(issue_values["technician"] or 0)
    repair_extra = Decimal(issue_values["extra"] or 0)
    adjustment_gain = Decimal(adjustments["gain"] or 0)
    operating = Decimal(tx["operating_expenses"] or 0) + Decimal(adjustments["loss"] or 0) + Decimal(adjustments["internal_use"] or 0)
    revenue = Decimal(invoice_revenue or 0) + sales - returns + Decimal(tx["outsource_income"] or 0) + adjustment_gain
    direct_costs = repair_parts + technician + repair_extra + cogs
    return {
        "repair_revenue": Decimal(invoice_revenue or 0), "inventory_sales": sales,
        "inventory_sales_returns": returns, "net_inventory_sales": sales - returns,
        "outsource_income": Decimal(tx["outsource_income"] or 0), "outsource_payable": Decimal(tx["outsource_payable"] or 0),
        "total_revenue": revenue, "repair_parts_cogs": repair_parts, "technician_cost": technician,
        "repair_extra_cost": repair_extra, "inventory_sale_cogs": Decimal(inventory_costs["sale"] or 0),
        "inventory_return_cogs_reversal": Decimal(inventory_costs["return_value"] or 0),
        "net_inventory_cogs": cogs, "direct_costs": direct_costs, "gross_profit": revenue - direct_costs,
        "operating_expenses": operating, "net_profit": revenue - direct_costs - operating,
        "cash_in": Decimal(tx["cash_in"] or 0), "cash_out": Decimal(tx["cash_out"] or 0),
        "net_cash_flow": Decimal(tx["net_cash_flow"] or 0),
    }


def _amounts(metrics):
    keys = (
        "repair_revenue", "inventory_sales", "inventory_sales_returns", "net_inventory_sales",
        "outsource_income", "total_revenue", "repair_parts_cogs", "technician_cost",
        "repair_extra_cost", "inventory_sale_cogs", "inventory_return_cogs_reversal",
        "net_inventory_cogs", "direct_costs", "gross_profit", "operating_expenses",
        "net_profit", "cash_in", "cash_out", "net_cash_flow",
    )
    return {key: str(metrics.get(key, Decimal("0"))) for key in keys}


@never_cache
@api_view(["GET"])
def financial_report(request):
    organization = _require_finance_access(request)
    today = timezone.localdate()
    first_of_month = today.replace(day=1)
    date_from = _date_param(request, "date_from", first_of_month)
    date_to = _date_param(request, "date_to", today)
    if date_to < date_from:
        raise ApiError("invalid_date_range", "تاریخ پایان نباید پیش از تاریخ آغاز باشد.", 400)
    span = (date_to - date_from).days + 1
    if span > 366:
        raise ApiError("date_range_too_large", "بازه گزارش حداکثر ۳۶۶ روز است.", 422)

    current, invoice_count = _metrics(organization.pk, date_from, date_to)
    previous_to = date_from - timedelta(days=1)
    previous_from = previous_to - timedelta(days=span - 1)
    previous, previous_invoice_count = _metrics(organization.pk, previous_from, previous_to)
    return response({
        "currency": "Toman",
        "period": {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "days": span},
        "previous_period": {"date_from": previous_from.isoformat(), "date_to": previous_to.isoformat()},
        "invoice_count": invoice_count,
        "previous_invoice_count": previous_invoice_count,
        "metrics": _amounts(current),
        "previous_metrics": _amounts(previous),
        "accounting_basis": {
            "revenue": "recognized invoices and inventory sales; receipts are not counted again as revenue",
            "expenses": "direct repair costs, inventory COGS, and operating expenses",
            "cash_flow": "realized external receipts minus realized external cash outflows",
        },
    })


@never_cache
@api_view(["GET"])
def debtors(request):
    organization = _require_finance_access(request)
    status_filter = (request.GET.get("status") or "debtor").strip().lower()
    if status_filter not in {"debtor", "creditor", "settled", "open", "all"}:
        raise ApiError("invalid_status", "فیلتر وضعیت مالی معتبر نیست.", 400)
    query = (request.GET.get("q") or "").strip()[:120]

    # Keep each counterparty in its own tenant and retain the same balance
    # semantics used by the workshop's existing subledger screen.
    parties = AccountParty.all_objects.filter(organization_id=organization.pk).order_by("name", "id")
    if query:
        parties = parties.filter(Q(name__icontains=query) | Q(phone__icontains=query) | Q(note__icontains=query))
    rows = []
    for party in parties.iterator(chunk_size=200):
        finance = party_financial_numbers(party)
        if status_filter == "open" and finance["financial_status"] == "settled":
            continue
        if status_filter in {"debtor", "creditor", "settled"} and finance["financial_status"] != status_filter:
            continue
        rows.append({
            "source": "party", "id": party.pk, "name": party.name, "phone": party.phone,
            "kind": party.kind, "status": finance["financial_status"],
            "debt": str(finance["debt"]), "credit": str(finance["credit"]),
            "balance": str(finance["balance"]), "last_activity": finance["last_activity"].isoformat() if finance.get("last_activity") else None,
        })

    party_phones = AccountParty.all_objects.filter(organization_id=organization.pk).exclude(phone="").values_list("phone", flat=True)
    customers = Customer.all_objects.filter(organization_id=organization.pk).exclude(phone__in=party_phones).order_by("name", "id")
    if query:
        customers = customers.filter(Q(name__icontains=query) | Q(phone__icontains=query) | Q(shop_name__icontains=query))
    # The customer helper follows the live invoice/ledger rules used in the
    # UI. Keep the result bounded by the database page limit after calculating
    # balances, and never accept an organization id from the query string.
    for customer in customers.iterator(chunk_size=200):
        finance = customer_financial_numbers(customer)
        if status_filter == "open" and finance["financial_status"] == "settled":
            continue
        if status_filter in {"debtor", "creditor", "settled"} and finance["financial_status"] != status_filter:
            continue
        rows.append({
            "source": "customer", "id": customer.pk, "name": customer.name, "phone": customer.phone,
            "kind": "colleague" if customer.is_colleague else "customer", "status": finance["financial_status"],
            "debt": str(finance["debt"]), "credit": str(finance["credit"]),
            "balance": str(finance["balance"]), "last_activity": customer.updated_at.isoformat() if customer.updated_at else None,
        })

    rows.sort(key=lambda row: (Decimal(row["debt"]), row["name"].casefold()), reverse=True)
    try:
        page = max(int(request.GET.get("page", 1)), 1)
        page_size = min(max(int(request.GET.get("page_size", 25)), 1), 100)
    except (TypeError, ValueError) as exc:
        raise ApiError("invalid_pagination", "شماره یا اندازه صفحه معتبر نیست.", 400) from exc
    total = len(rows)
    start = (page - 1) * page_size
    items = rows[start:start + page_size]
    return response({
        "items": items,
        "totals": {
            "debt": str(sum((Decimal(row["debt"]) for row in rows), Decimal("0"))),
            "credit": str(sum((Decimal(row["credit"]) for row in rows), Decimal("0"))),
            "debtors": sum(row["status"] == "debtor" for row in rows),
            "creditors": sum(row["status"] == "creditor" for row in rows),
        },
        "pagination": {"page": page, "page_size": page_size, "total": total, "has_next": start + page_size < total},
        "currency": "Toman",
    })
