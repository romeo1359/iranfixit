from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import InventoryMovement, InventoryPart


INBOUND_KINDS = {"in", "return", "replacement_in"}
OUTBOUND_KINDS = {"out", "use", "return_supplier"}


def _decimal(value):
    try:
        return Decimal(value or 0)
    except Exception as exc:
        raise ValidationError("مقدار عددی موجودی معتبر نیست.") from exc


@transaction.atomic
def post_stock_movement(
    part,
    *,
    kind,
    quantity=None,
    target_quantity=None,
    unit_price=0,
    sale_price=None,
    actor=None,
    repair=None,
    inventory_invoice=None,
    reference="",
    note="",
    product_name="",
    parent_brand="",
    parent_model="",
    parent_category="",
    parent_part="",
    color="",
):
    """Post one auditable stock movement under a row lock.

    All stock-changing workflows use this function so negative inventory,
    concurrent lost updates and movements without before/after balances are
    prevented consistently.
    """
    part_id = getattr(part, "pk", part)
    locked = InventoryPart.objects.select_for_update().select_related("master_item").get(pk=part_id)
    before = _decimal(locked.quantity)
    unit_price = _decimal(unit_price)
    if unit_price < 0:
        raise ValidationError("قیمت واحد نمی‌تواند منفی باشد.")

    if kind == "adjust":
        if target_quantity is None:
            raise ValidationError("موجودی نهایی برای اصلاح موجودی الزامی است.")
        after = _decimal(target_quantity)
        if after < 0:
            raise ValidationError("موجودی نهایی نمی‌تواند منفی باشد.")
        movement_quantity = abs(after - before)
        if movement_quantity == 0:
            raise ValidationError("موجودی جدید با موجودی فعلی یکسان است.")
    else:
        movement_quantity = _decimal(quantity)
        if movement_quantity <= 0:
            raise ValidationError("تعداد گردش انبار باید بیشتر از صفر باشد.")
        if kind in INBOUND_KINDS:
            after = before + movement_quantity
        elif kind in OUTBOUND_KINDS:
            if movement_quantity > before:
                raise ValidationError(f"موجودی کافی نیست؛ موجودی فعلی {before} است.")
            after = before - movement_quantity
        else:
            raise ValidationError("نوع گردش انبار معتبر نیست.")

    old_value = before * _decimal(locked.avg_buy_price)
    locked.quantity = after
    update_fields = ["quantity", "updated_at"]
    color = (color or "").strip()[:80]
    if color:
        color_stock = dict(locked.color_stock or {})
        color_before = _decimal(color_stock.get(color, 0))
        if kind in INBOUND_KINDS:
            color_after = color_before + movement_quantity
        elif kind in OUTBOUND_KINDS:
            if movement_quantity > color_before:
                raise ValidationError(f"موجودی رنگ {color} کافی نیست؛ موجودی این رنگ {color_before} است.")
            color_after = color_before - movement_quantity
        else:
            color_after = color_before
        color_stock[color] = str(color_after)
        locked.color_stock = color_stock
        update_fields.append("color_stock")
    if kind == "in" and unit_price > 0 and after > 0:
        locked.avg_buy_price = (old_value + movement_quantity * unit_price) / after
        update_fields.append("avg_buy_price")
    if sale_price is not None and _decimal(sale_price) > 0:
        locked.sale_price = _decimal(sale_price)
        update_fields.append("sale_price")
    locked.save(update_fields=update_fields)

    movement = InventoryMovement.objects.create(
        part=locked,
        repair=repair,
        kind=kind,
        quantity=movement_quantity,
        unit_price=unit_price,
        product_name=(product_name or "")[:180],
        parent_brand=(parent_brand or "")[:120],
        parent_model=(parent_model or "")[:180],
        parent_category=(parent_category or "")[:160],
        parent_part=(parent_part or "")[:180],
        note=(note or "")[:260],
        inventory_invoice=inventory_invoice,
        stock_before=before,
        stock_after=after,
        created_by=actor if getattr(actor, "is_authenticated", False) else None,
        reference=(reference or "")[:120],
        color=color,
    )
    return locked, movement
