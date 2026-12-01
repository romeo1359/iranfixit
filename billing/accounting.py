from __future__ import annotations

from decimal import Decimal


def money(value) -> Decimal:
    """Return a safe Decimal for persisted money fields."""
    return Decimal(value or 0)


def invoice_outstanding_amount(invoice) -> Decimal:
    """Current amount still owed by the customer for one invoice.

    ``credit_amount`` is the unpaid remainder classified as deferred/credit at
    delivery time.  It is not a payment and must never reduce the receivable.
    Only discount, deposit and actual payments settle an invoice.
    """
    if invoice is None or getattr(invoice, "is_paid", False):
        return Decimal("0")
    due = (
        money(invoice.total_cost)
        - money(invoice.discount_amount)
        - money(invoice.deposit_amount)
        - money(invoice.paid_amount)
    )
    return max(due, Decimal("0"))


def synchronize_invoice_credit_balance(invoice) -> Decimal:
    """Keep the informational deferred-debt field equal to current debt."""
    due = invoice_outstanding_amount(invoice)
    invoice.credit_amount = due
    return due
