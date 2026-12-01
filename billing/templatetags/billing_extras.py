from decimal import Decimal, InvalidOperation
from django import template

register = template.Library()
FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

@register.filter
def money_fa(value):
    try:
        amount = Decimal(str(value or 0))
    except (InvalidOperation, ValueError, TypeError):
        amount = Decimal("0")
    return f"{int(amount):,}".translate(FA)

@register.filter
def digits_fa(value):
    return str(value or "").translate(FA)


@register.filter
def model_without_brand(value, brand):
    """Display the concise model label used by the shared device catalog."""
    from repairs.catalog_names import normalize_catalog_model_name
    return normalize_catalog_model_name(value, brand)


@register.filter
def elided_pages(page):
    """Small, scalable page-number window for list templates."""
    if not page:
        return []
    try:
        return list(page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1))
    except (AttributeError, TypeError, ValueError):
        return []


@register.filter
def elided_page_numbers(total, current=1):
    try:
        from django.core.paginator import Paginator
        paginator = Paginator(range(int(total)), 1)
        return list(paginator.get_elided_page_range(int(current), on_each_side=2, on_ends=1))
    except (TypeError, ValueError):
        return []
