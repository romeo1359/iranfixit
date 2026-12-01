"""Authoritative financial-reporting semantics.

This module deliberately separates three different concepts that were mixed in
older dashboards:

* source documents (repair/inventory invoices) -> accrual revenue,
* cost snapshots (repair issue costs / inventory movements) -> COGS,
* financial transactions -> cash flow, settlement and operating expenses.

A receipt is not revenue, a payment is not an expense, and buying inventory is
not COGS until that inventory is sold/consumed.
"""
from __future__ import annotations

from decimal import Decimal

from django.db.models import Case, DecimalField, ExpressionWrapper, F, Q, Sum, Value, When
from django.db.models.functions import Coalesce

from billing.models import FinancialTransaction, InventoryInvoice


ZERO = Decimal("0")
MONEY = DecimalField(max_digits=24, decimal_places=2)
REALIZED_MONEY = Q(method__in=["cash", "card", "transfer", "gateway"]) | Q(
    method="check", bank__isnull=False
)
EXTERNAL_CASH_IN_KINDS = {"receipt", "purchase_return", "sale"}
EXTERNAL_CASH_OUT_KINDS = {"payment", "purchase", "expense", "petty_out", "sale_return"}
OPERATING_EXPENSE_KINDS = {"expense", "petty_out"}


def money(value) -> Decimal:
    return Decimal(value or 0)


def _sum(queryset, *, filter_q=None, expression="amount") -> Decimal:
    kwargs = {}
    if filter_q is not None:
        kwargs["filter"] = filter_q
    value = queryset.aggregate(total=Coalesce(Sum(expression, **kwargs), Value(ZERO), output_field=MONEY))["total"]
    return money(value)


def transaction_reporting_metrics(queryset):
    """Return ledger-derived metrics without treating settlements as P&L.

    ``outsource_income`` is an accrual source document in its own right because
    the shared outsource job cannot be FK-linked across tenant schemas. Regular
    sale/purchase rows are *not* used for P&L; InventoryInvoice is authoritative
    for those to avoid split-payment double counting.
    """
    outsource_income = _sum(queryset, filter_q=Q(kind="outsource_income"))
    outsource_payable = _sum(queryset, filter_q=Q(kind="outsource_payable"))
    operating_expenses = _sum(queryset, filter_q=Q(kind__in=OPERATING_EXPENSE_KINDS))

    realized = queryset.filter(REALIZED_MONEY)
    cash_in = _sum(realized, filter_q=Q(kind__in=EXTERNAL_CASH_IN_KINDS))
    cash_out = _sum(realized, filter_q=Q(kind__in=EXTERNAL_CASH_OUT_KINDS))
    return {
        "outsource_income": outsource_income,
        "outsource_payable": outsource_payable,
        "operating_expenses": operating_expenses,
        "cash_in": cash_in,
        "cash_out": cash_out,
        "net_cash_flow": cash_in - cash_out,
    }


def inventory_document_metrics(*, organization_id, date_from, date_to):
    docs = InventoryInvoice.all_objects.filter(
        organization_id=organization_id,
        transaction_date__gte=date_from,
        transaction_date__lte=date_to,
    )
    net_base = ExpressionWrapper(F("subtotal") - F("discount_amount"), output_field=MONEY)
    values = docs.aggregate(
        sale=Coalesce(Sum(net_base, filter=Q(document_type="sale")), Value(ZERO), output_field=MONEY),
        sale_return=Coalesce(Sum(net_base, filter=Q(document_type="sale_return")), Value(ZERO), output_field=MONEY),
        purchase=Coalesce(Sum(net_base, filter=Q(document_type="purchase")), Value(ZERO), output_field=MONEY),
        purchase_return=Coalesce(Sum(net_base, filter=Q(document_type="purchase_return")), Value(ZERO), output_field=MONEY),
        sales_tax=Coalesce(Sum("tax_amount", filter=Q(document_type="sale")), Value(ZERO), output_field=MONEY),
        sales_return_tax=Coalesce(Sum("tax_amount", filter=Q(document_type="sale_return")), Value(ZERO), output_field=MONEY),
        purchase_tax=Coalesce(Sum("tax_amount", filter=Q(document_type="purchase")), Value(ZERO), output_field=MONEY),
        purchase_return_tax=Coalesce(Sum("tax_amount", filter=Q(document_type="purchase_return")), Value(ZERO), output_field=MONEY),
    )
    sale = money(values["sale"])
    sale_return = money(values["sale_return"])
    purchase = money(values["purchase"])
    purchase_return = money(values["purchase_return"])
    return {
        # Tax is settlement/cash-flow, not workshop revenue or inventory cost.
        "inventory_sales": sale,
        "inventory_sales_returns": sale_return,
        "net_inventory_sales": sale - sale_return,
        "inventory_purchases": purchase,
        "inventory_purchase_returns": purchase_return,
        "net_inventory_purchases": purchase - purchase_return,
        "inventory_sales_tax": money(values["sales_tax"]) - money(values["sales_return_tax"]),
        "inventory_purchase_tax": money(values["purchase_tax"]) - money(values["purchase_return_tax"]),
    }


def inventory_sale_cogs(*, organization_id, date_from, date_to):
    """Weighted-average COGS for standalone inventory sales.

    New rows carry an immutable ``cost_unit_price`` snapshot. Legacy standalone
    sale rows did not, so they fall back to the part's current average cost and
    are counted separately for the integrity audit. A restocked customer return
    reverses COGS; a scrapped return does not, because the inventory asset was not
    restored.
    """
    from repairs.models import InventoryMovement

    qs = InventoryMovement.all_objects.filter(
        organization_id=organization_id,
        inventory_invoice__transaction_date__gte=date_from,
        inventory_invoice__transaction_date__lte=date_to,
    ).select_related("part", "inventory_invoice")
    effective_cost = Case(
        When(cost_unit_price__gt=0, then=F("cost_unit_price")),
        default=F("part__avg_buy_price"),
        output_field=MONEY,
    )
    line_cost = ExpressionWrapper(F("quantity") * effective_cost, output_field=MONEY)
    sale_cogs = _sum(
        qs,
        filter_q=Q(kind="out", inventory_invoice__document_type="sale"),
        expression=line_cost,
    )
    restock_reversal = _sum(
        qs,
        filter_q=Q(kind="return", inventory_invoice__document_type="sale_return"),
        expression=line_cost,
    )
    legacy_missing = qs.filter(
        kind="out",
        inventory_invoice__document_type="sale",
        cost_unit_price__lte=0,
    ).count()
    return {
        "inventory_sale_cogs": sale_cogs,
        "inventory_return_cogs_reversal": restock_reversal,
        "net_inventory_cogs": sale_cogs - restock_reversal,
        "legacy_inventory_cost_rows": legacy_missing,
    }


def inventory_adjustment_metrics(*, organization_id, date_from, date_to):
    """Value auditable manual stock-count adjustments at frozen cost basis.

    Commercial purchases/sales are intentionally excluded. A manual decrease or
    internal use without a repair is an inventory loss/consumption expense; a
    manual increase is an inventory gain. Only ``reference=manual:*`` rows enter
    P&L so historical imports or technical repair movements are not reclassified.
    """
    from repairs.models import InventoryMovement

    qs = InventoryMovement.all_objects.filter(
        organization_id=organization_id,
        created_at__date__gte=date_from,
        created_at__date__lte=date_to,
        reference__startswith="manual:",
    ).select_related("part")
    effective_cost = Case(
        When(cost_unit_price__gt=0, then=F("cost_unit_price")),
        default=F("part__avg_buy_price"),
        output_field=MONEY,
    )
    adjust_qty = ExpressionWrapper(
        Case(
            When(stock_before__gt=F("stock_after"), then=F("stock_before") - F("stock_after")),
            default=Value(ZERO),
            output_field=MONEY,
        ),
        output_field=MONEY,
    )
    gain_qty = ExpressionWrapper(
        Case(
            When(stock_after__gt=F("stock_before"), then=F("stock_after") - F("stock_before")),
            default=Value(ZERO),
            output_field=MONEY,
        ),
        output_field=MONEY,
    )
    adjustment_loss = _sum(
        qs.filter(kind="adjust"),
        expression=ExpressionWrapper(adjust_qty * effective_cost, output_field=MONEY),
    )
    adjustment_gain = _sum(
        qs.filter(kind="adjust"),
        expression=ExpressionWrapper(gain_qty * effective_cost, output_field=MONEY),
    )
    internal_use = _sum(
        qs.filter(kind="use", repair__isnull=True),
        expression=ExpressionWrapper(F("quantity") * effective_cost, output_field=MONEY),
    )
    return {
        "inventory_adjustment_loss": adjustment_loss,
        "inventory_adjustment_gain": adjustment_gain,
        "inventory_internal_use": internal_use,
        "inventory_adjustment_expense": adjustment_loss + internal_use,
    }


def profit_and_loss_metrics(
    *,
    organization_id,
    date_from,
    date_to,
    invoices,
    issue_costs,
    transactions=None,
):
    """Build one accrual P&L and external cash-flow snapshot for a tenant."""
    transactions = transactions if transactions is not None else FinancialTransaction.all_objects.filter(
        organization_id=organization_id,
        transaction_date__gte=date_from,
        transaction_date__lte=date_to,
    )
    invoice_values = invoices.aggregate(
        revenue=Coalesce(Sum(F("total_cost") - F("discount_amount")), Value(ZERO), output_field=MONEY)
    )
    repair_revenue = money(invoice_values["revenue"])
    issue_values = issue_costs.aggregate(
        parts=Coalesce(Sum("part_buy_price"), Value(ZERO), output_field=MONEY),
        technician=Coalesce(Sum("technician_fee"), Value(ZERO), output_field=MONEY),
        extra=Coalesce(Sum("extra_cost"), Value(ZERO), output_field=MONEY),
    )
    repair_parts_cogs = money(issue_values["parts"])
    technician_cost = money(issue_values["technician"])
    repair_extra_cost = money(issue_values["extra"])

    tx = transaction_reporting_metrics(transactions)
    docs = inventory_document_metrics(
        organization_id=organization_id, date_from=date_from, date_to=date_to
    )
    cogs = inventory_sale_cogs(
        organization_id=organization_id, date_from=date_from, date_to=date_to
    )
    adjustments = inventory_adjustment_metrics(
        organization_id=organization_id, date_from=date_from, date_to=date_to
    )

    total_revenue = (
        repair_revenue + docs["net_inventory_sales"] + tx["outsource_income"]
        + adjustments["inventory_adjustment_gain"]
    )
    direct_costs = repair_parts_cogs + technician_cost + repair_extra_cost + cogs["net_inventory_cogs"]
    gross_profit = total_revenue - direct_costs
    operating_expenses = tx["operating_expenses"] + adjustments["inventory_adjustment_expense"]
    net_profit = gross_profit - operating_expenses
    return {
        "repair_revenue": repair_revenue,
        "repair_parts_cogs": repair_parts_cogs,
        "technician_cost": technician_cost,
        "repair_extra_cost": repair_extra_cost,
        "total_revenue": total_revenue,
        "direct_costs": direct_costs,
        "gross_profit": gross_profit,
        "net_profit": net_profit,
        **tx,
        **docs,
        **cogs,
        **adjustments,
        "operating_expenses": operating_expenses,
    }
