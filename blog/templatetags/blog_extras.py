from django import template

register = template.Library()


@register.filter
def digits_fa(value):
    mapping = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
    return str(value if value is not None else "").translate(mapping)
