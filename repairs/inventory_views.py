"""Inventory, returns, and stock reports.

Generated from the former monolithic ``repairs.views`` module.
"""

from .view_support import *
from .security import panel_capabilities_for_user

def part_should_have_color(name, category_title=""):
    text = f"{name or ''} {category_title or ''}".lower()
    keywords = ["lcd", "ال سی دی", "ال‌سی‌دی", "تاچ", "تاچ ال سی دی", "قاب", "درب پشت", "خشاب", "خشاب سیم", "sim tray"]
    return any(k in text for k in keywords)

def default_part_colors():
    return "مشکی، سفید، طلایی، نقره‌ای، آبی، سبز، بنفش، قرمز"

def inventory_management(request):
    organization = panel_organization_for_feature(request.user, request)
    seller_queryset = part_sellers_for_workshop(organization)
    platform_categories = PlatformCatalogItem.objects.filter(item_type="part_category", is_active=True).order_by("sort_order", "name")
    platform_part_items = PlatformCatalogItem.objects.filter(item_type="part_item", is_active=True).order_by("category", "sort_order", "name")
    platform_device_brands = PlatformCatalogItem.objects.filter(item_type="device_brand", is_active=True).only("id", "name", "sort_order").order_by("sort_order", "name")
    platform_device_models = PlatformCatalogItem.objects.filter(item_type="device_model", is_active=True).only("id", "name", "parent_name", "sort_order").order_by("parent_name", "sort_order", "name")
    can_view_private_prices = not request.user.is_superuser or AccountProfile.objects.filter(
        user=request.user,
        can_view_private_inventory_prices=True,
    ).exists()

    def platform_part_for_post():
        catalog_id = request.POST.get("platform_part_id")
        if catalog_id:
            return platform_part_items.filter(pk=catalog_id).first()
        # Compatibility for older clients: a submitted free-text name is only
        # accepted when it exactly matches an active مرکز کنترل catalog item.
        return platform_part_items.filter(name__iexact=(request.POST.get("name") or "").strip()).first()

    def catalog_values(value):
        return {
            normalize_digits(item).strip().casefold()
            for item in (value or "").replace("،", ",").replace(";", ",").replace("؛", ",").split(",")
            if normalize_digits(item).strip()
        }

    def catalog_device_error(catalog_item, brand, model):
        """Validate an inventory variant against the central catalog and device tree."""
        selected_model = None
        if brand and not platform_device_brands.filter(name=brand).exists():
            return "برند دستگاه باید از فهرست فعال مرکز کنترل انتخاب شود.", None
        if model:
            selected_model = platform_device_models.filter(name=model, parent_name=brand).first()
            if not selected_model:
                return "مدل انتخاب‌شده متعلق به برند انتخاب‌شده نیست یا در مخزن فعال وجود ندارد.", None

        allowed_brands = catalog_values(catalog_item.compatible_brands)
        allowed_models = catalog_values(catalog_item.compatible_models)
        normalized_brand = normalize_digits(brand).strip().casefold()
        normalized_model = normalize_digits(model).strip().casefold()
        legacy_brand = normalize_digits(catalog_item.parent_name).strip().casefold()

        if allowed_brands and normalized_brand not in allowed_brands:
            return "برند انتخاب‌شده در فهرست برندهای سازگار قطعه مرجع نیست.", None
        if allowed_models and normalized_model and normalized_model not in allowed_models:
            return "مدل انتخاب‌شده در فهرست مدل‌های سازگار قطعه مرجع نیست.", None
        # parent_name is legacy/default metadata. It is only a compatibility
        # restriction when the catalog has no explicit multi-brand/model list.
        if legacy_brand and not allowed_brands and not allowed_models and normalized_brand != legacy_brand:
            return "این قطعه فقط برای برند پیش‌فرض ثبت‌شده در مرکز کنترل تعریف شده است.", None
        return "", selected_model

    def selected_color_error(catalog_item, color):
        if not color:
            return ""
        if not catalog_item.has_color_variant:
            return "برای این قطعه در مرکز کنترل تنوع رنگ تعریف نشده است؛ رنگ را خالی بگذارید."
        allowed_colors = catalog_values(catalog_item.color_options)
        active_colors = catalog_values(
            ",".join(PlatformCatalogItem.objects.filter(item_type="device_color", is_active=True).values_list("name", flat=True))
        )
        if allowed_colors and normalize_digits(color).strip().casefold() not in allowed_colors:
            return "رنگ انتخاب‌شده در گزینه‌های مجاز این قطعه نیست."
        if active_colors and normalize_digits(color).strip().casefold() not in active_colors:
            return "رنگ باید از فهرست رنگ‌های فعال مرکز کنترل انتخاب شود."
        return ""

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "inventory_return_create":
            part = get_object_or_404(InventoryPart.objects.select_related("master_item"), pk=request.POST.get("part_id"))
            supplier_party = AccountParty.objects.filter(pk=request.POST.get("supplier_party_id"), kind__in=["internal_seller", "company"]).first()
            quantity = normalize_stock_quantity(request.POST.get("quantity"))
            reason = request.POST.get("reason") if request.POST.get("reason") in dict(InventoryReturn.REASONS) else "other"
            reason_note = safe_user_text(request.POST.get("reason_note"), max_length=1200, multiline=True)
            if not supplier_party:
                messages.error(request, "برای مرجوعی، تأمین‌کننده را از طرف‌حساب‌های نوع تأمین‌کننده انتخاب کنید.")
                return redirect("repairs:inventory")
            if quantity <= 0 or quantity > (part.quantity or Decimal("0")):
                messages.error(request, "تعداد مرجوعی باید بیشتر از صفر و حداکثر برابر موجودی فعلی باشد.")
                return redirect("repairs:inventory")
            source_line = (
                InventoryInvoiceLine.objects.filter(
                    part=part,
                    invoice__document_type="purchase",
                    invoice__party=supplier_party,
                )
                .select_related("invoice")
                .order_by("-invoice__transaction_date", "-id")
                .first()
            )
            with transaction.atomic():
                locked_part = InventoryPart.objects.select_for_update().get(pk=part.pk)
                if quantity > (locked_part.quantity or Decimal("0")):
                    messages.error(request, "موجودی قطعه هم‌زمان تغییر کرده است؛ صفحه را تازه کنید.")
                    return redirect("repairs:inventory")
                locked_part.quantity = (locked_part.quantity or Decimal("0")) - quantity
                locked_part.save(update_fields=["quantity", "updated_at"])
                return_case = InventoryReturn.objects.create(
                    part=locked_part,
                    source_invoice_line=source_line,
                    supplier_party=supplier_party,
                    quantity=quantity,
                    amount=quantity * (source_line.unit_price if source_line else (locked_part.avg_buy_price or Decimal("0"))),
                    reason=reason,
                    reason_note=reason_note,
                    stock_removed=True,
                    requested_by=request.user,
                )
                InventoryMovement.objects.create(
                    part=locked_part,
                    kind="return_supplier",
                    quantity=quantity,
                    unit_price=source_line.unit_price if source_line else locked_part.avg_buy_price,
                    inventory_invoice=source_line.invoice if source_line else None,
                    note=f"مرجوعی شماره {return_case.id} به {supplier_party.name}: {return_case.get_reason_display()}",
                )
            messages.success(request, f"مرجوعی شماره {return_case.id} ثبت شد و قطعه تا تعیین تکلیف از موجودی قابل فروش خارج شد.")
        elif action == "inventory_return_resolve":
            return_case = get_object_or_404(InventoryReturn.objects.select_related("part"), pk=request.POST.get("return_id"))
            decision = request.POST.get("decision") or ""
            decision_map = {
                "refund": ("refunded", "refund", False),
                "replacement_received": ("completed", "replacement", True),
                "repaired_received": ("completed", "repair", True),
                "rejected_returned": ("rejected", "rejected", True),
            }
            if decision not in decision_map:
                messages.error(request, "نتیجه تعیین تکلیف مرجوعی معتبر نیست.")
                return redirect("repairs:inventory")
            new_status, resolution, restore_stock = decision_map[decision]
            workshop_note = safe_user_text(request.POST.get("workshop_note"), max_length=1200, multiline=True)
            with transaction.atomic():
                return_case = InventoryReturn.objects.select_for_update().select_related("part").get(pk=return_case.pk)
                if return_case.status in {"refunded", "completed"}:
                    messages.warning(request, "این مرجوعی قبلاً بسته شده است.")
                    return redirect("repairs:inventory")
                if restore_stock and return_case.part_id and not return_case.stock_restored:
                    locked_part = InventoryPart.objects.select_for_update().get(pk=return_case.part_id)
                    locked_part.quantity = (locked_part.quantity or Decimal("0")) + return_case.quantity
                    locked_part.save(update_fields=["quantity", "updated_at"])
                    InventoryMovement.objects.create(
                        part=locked_part,
                        kind="replacement_in" if resolution in {"replacement", "repair"} else "return",
                        quantity=return_case.quantity,
                        unit_price=locked_part.avg_buy_price,
                        note=f"تعیین تکلیف مرجوعی شماره {return_case.id}: {dict(InventoryReturn.RESOLUTIONS).get(resolution)}",
                    )
                    return_case.stock_restored = True
                return_case.status = new_status
                return_case.resolution = resolution
                return_case.workshop_note = workshop_note
                return_case.resolved_by = request.user
                return_case.resolved_at = timezone.now()
                return_case.save(update_fields=["status", "resolution", "workshop_note", "resolved_by", "resolved_at", "stock_restored", "updated_at"])
            messages.success(request, "مرجوعی تعیین تکلیف و گردش موجودی آن ثبت شد.")
        elif action in {"category_create", "category_update", "category_deactivate"}:
            messages.warning(request, "دسته‌بندی قطعات فقط توسط مالک مرکز کنترل در مرکز کنترل قابل مدیریت است.")
        elif action == "part_create":
            catalog_item = platform_part_for_post()
            if not catalog_item:
                messages.error(request, "قطعه انتخاب‌شده در منبع فعال مرکز کنترل وجود ندارد.")
                return redirect("repairs:inventory")
            if not platform_categories.filter(name=catalog_item.category).exists():
                messages.error(request, "دسته این قطعه در مرکز کنترل فعال نیست؛ ابتدا منبع مرکزی را اصلاح کنید.")
                return redirect("repairs:inventory")
            part_image = request.FILES.get("part_image")
            image_error = validate_image_upload(part_image) if part_image else ""
            if image_error:
                messages.error(request, image_error)
                return redirect("repairs:inventory")
            selected_device_brand = normalize_digits(request.POST.get("selected_device_brand") or "").strip()[:120]
            selected_device_model = normalize_digits(request.POST.get("selected_device_model") or "").strip()[:180]
            selected_part_category = normalize_digits(request.POST.get("selected_part_category") or "").strip()[:160]
            if not selected_device_brand or not selected_device_model or not selected_part_category:
                messages.error(request, "برند والد، مدل والد و دسته والد برای افزودن قطعه الزامی هستند.")
                return redirect("repairs:inventory")
            if selected_part_category != (catalog_item.category or "").strip():
                messages.error(request, "دسته والد انتخاب‌شده با دسته قطعه مرجع یکسان نیست.")
                return redirect("repairs:inventory")
            compatibility_error, _selected_model_item = catalog_device_error(
                catalog_item, selected_device_brand, selected_device_model
            )
            if compatibility_error:
                messages.error(request, compatibility_error)
                return redirect("repairs:inventory")
            selected_color = normalize_digits(request.POST.get("selected_color") or "").strip()[:80]
            color_error = selected_color_error(catalog_item, selected_color)
            if color_error:
                messages.error(request, color_error)
                return redirect("repairs:inventory")
            # The central catalog owns the quality for centrally-managed SKUs.
            # Keep the legacy local quality only for older catalog entries that
            # have not yet been enriched by a platform administrator.
            selected_quality = "other" if catalog_item.part_quality else (request.POST.get("quality") or "other").strip()[:20]
            if not catalog_item.part_quality and selected_quality not in dict(InventoryPart.QUALITY):
                messages.error(request, "کیفیت انتخاب‌شده معتبر نیست.")
                return redirect("repairs:inventory")
            variant_lookup = {
                "master_item": catalog_item,
                "selected_device_brand": selected_device_brand,
                "selected_device_model": selected_device_model,
                "selected_color": selected_color,
                "legacy_quality": selected_quality,
            }
            existing_part = InventoryPart.objects.filter(**variant_lookup).first()
            if existing_part and existing_part.is_active:
                messages.warning(request, "این ترکیب قطعه، برند، مدل، رنگ و کیفیت قبلاً در انبار ثبت شده است؛ موجودی همان مورد را از مسیر ورود کالا افزایش دهید.")
                return redirect("repairs:inventory")
            inventory_imei = only_digits(request.POST.get("imei"))
            if inventory_imei:
                inventory_imei_check = validate_imei(inventory_imei)
                if not inventory_imei_check.ok or inventory_imei_check.mode != "online":
                    messages.error(request, inventory_imei_check.message or "IMEI قطعه معتبر نیست.")
                    return redirect("repairs:inventory")
            private_values = {
                # Defining a catalog card must never create stock. Only a
                # purchase invoice is allowed to increase on-hand quantity.
                "quantity": existing_part.quantity if existing_part else Decimal("0"),
                "min_stock": normalize_stock_quantity(request.POST.get("min_stock")),
                "legacy_quality": selected_quality,
                "selected_device_brand": selected_device_brand,
                "selected_device_model": selected_device_model,
                "selected_color": selected_color,
                "warranty_days": int(only_digits(request.POST.get("warranty_days")) or 0),
                "serial_number": normalize_digits(request.POST.get("serial_number") or "").strip()[:120],
                "imei": inventory_imei,
                "note": request.POST.get("note", "").strip(),
            }
            if can_view_private_prices:
                private_values.update({
                    "avg_buy_price": existing_part.avg_buy_price if existing_part else Decimal("0"),
                    "sale_price": normalize_money(request.POST.get("sale_price")),
                })
            if existing_part:
                part = existing_part
                for field, value in private_values.items():
                    setattr(part, field, value)
                if part_image:
                    part.part_image = part_image
                part.is_active = True
                part.created_by = part.created_by or request.user
                update_fields = [*private_values, "is_active", "created_by", "updated_at"]
                if part_image:
                    update_fields.append("part_image")
                part.save(update_fields=update_fields)
            else:
                try:
                    with transaction.atomic():
                        part = InventoryPart.objects.create(
                            master_item=catalog_item,
                            created_by=request.user,
                            legacy_sku=catalog_item.code,
                            legacy_name=catalog_item.name,
                            legacy_compatible_brands=catalog_item.compatible_brands,
                            legacy_compatible_models=catalog_item.compatible_models,
                            legacy_has_color_variant=catalog_item.has_color_variant,
                            legacy_color_options=catalog_item.color_options,
                            part_image=part_image,
                            **private_values,
                        )
                except IntegrityError:
                    messages.warning(request, "این ترکیب قطعه و مشخصات همین حالا توسط کاربر دیگری ثبت شد؛ موجودی همان مورد را افزایش دهید.")
                    return redirect("repairs:inventory")
            organization = getattr(request, "organization", None)
            if organization:
                MasterItemAdoption.objects.update_or_create(
                    master_item=catalog_item,
                    organization=organization,
                    defaults={"is_active": True, "selected_by": request.user},
                )
        elif action == "part_update":
            part = get_object_or_404(InventoryPart.objects.select_related("master_item"), id=request.POST.get("part_id"))
            part_image = request.FILES.get("part_image")
            image_error = validate_image_upload(part_image) if part_image else ""
            if image_error:
                messages.error(request, image_error)
                return redirect("repairs:inventory")
            selected_device_brand = normalize_digits(request.POST.get("selected_device_brand") or "").strip()[:120]
            selected_device_model = normalize_digits(request.POST.get("selected_device_model") or "").strip()[:180]
            master_item = part.master_item
            if master_item:
                compatibility_error, _selected_model_item = catalog_device_error(master_item, selected_device_brand, selected_device_model)
                if compatibility_error:
                    messages.error(request, compatibility_error)
                    return redirect("repairs:inventory")
                selected_color = normalize_digits(request.POST.get("selected_color") or "").strip()[:80]
                color_error = selected_color_error(master_item, selected_color)
                if color_error:
                    messages.error(request, color_error)
                    return redirect("repairs:inventory")
            else:
                selected_color = normalize_digits(request.POST.get("selected_color") or "").strip()[:80]
            selected_quality = part.legacy_quality if (part.master_item and part.master_item.part_quality) else (request.POST.get("quality") or part.legacy_quality or "other").strip()[:20]
            if not (part.master_item and part.master_item.part_quality) and selected_quality not in dict(InventoryPart.QUALITY):
                messages.error(request, "کیفیت انتخاب‌شده معتبر نیست.")
                return redirect("repairs:inventory")
            duplicate_variant = None
            if part.master_item_id:
                duplicate_variant = InventoryPart.objects.filter(
                    master_item_id=part.master_item_id,
                    selected_device_brand=selected_device_brand,
                    selected_device_model=selected_device_model,
                    selected_color=selected_color,
                    legacy_quality=selected_quality,
                ).exclude(pk=part.pk).first()
            if duplicate_variant:
                messages.error(request, "این ترکیب قطعه، برند، مدل، رنگ و کیفیت قبلاً ثبت شده است؛ رکورد تکراری ایجاد نمی‌شود.")
                return redirect("repairs:inventory")
            part.min_stock = normalize_stock_quantity(request.POST.get("min_stock"))
            part.legacy_quality = selected_quality
            part.selected_device_brand = selected_device_brand
            part.selected_device_model = selected_device_model
            part.selected_color = selected_color
            part.warranty_days = int(only_digits(request.POST.get("warranty_days")) or 0)
            part.serial_number = normalize_digits(request.POST.get("serial_number") or "").strip()[:120]
            inventory_imei = only_digits(request.POST.get("imei"))
            if inventory_imei:
                inventory_imei_check = validate_imei(inventory_imei)
                if not inventory_imei_check.ok or inventory_imei_check.mode != "online":
                    messages.error(request, inventory_imei_check.message or "IMEI قطعه معتبر نیست.")
                    return redirect("repairs:inventory")
            part.imei = inventory_imei
            if can_view_private_prices:
                part.avg_buy_price = normalize_money(request.POST.get("avg_buy_price"))
                part.sale_price = normalize_money(request.POST.get("sale_price"))
            part.note = request.POST.get("note", "").strip()
            update_fields = ["min_stock", "legacy_quality", "selected_device_brand", "selected_device_model", "selected_color", "warranty_days", "serial_number", "imei", "avg_buy_price", "sale_price", "note", "updated_at"]
            if part_image:
                part.part_image = part_image
                update_fields.append("part_image")
            elif request.POST.get("remove_part_image") == "on":
                part.part_image = None
                update_fields.append("part_image")
            part.save(update_fields=update_fields)
        elif action == "part_deactivate":
            part = get_object_or_404(InventoryPart.objects.select_related("master_item"), id=request.POST.get("part_id"))
            part.is_active = False
            part.save(update_fields=["is_active", "updated_at"])
            organization = getattr(request, "organization", None)
            if organization and part.master_item_id:
                MasterItemAdoption.objects.filter(master_item_id=part.master_item_id, organization=organization).update(is_active=False)
        elif action in {"stock_in", "stock_out", "stock_use", "stock_adjust"}:
            part = get_object_or_404(InventoryPart, id=request.POST.get("part_id"))
            qty = normalize_stock_quantity(request.POST.get("quantity"))
            if action == "stock_adjust" or qty > 0:
                unit_price = (normalize_money(request.POST.get("unit_price")) if can_view_private_prices else Decimal("0")) or part.avg_buy_price
                repair_id = request.POST.get("repair") or None
                note = request.POST.get("note", "").strip()
                kind_map = {"stock_in": "in", "stock_out": "out", "stock_use": "use", "stock_adjust": "adjust"}
                try:
                    post_stock_movement(
                        part,
                        kind=kind_map[action],
                        quantity=qty if action != "stock_adjust" else None,
                        target_quantity=qty if action == "stock_adjust" else None,
                        unit_price=unit_price,
                        actor=request.user,
                        repair=Repair.objects.filter(pk=repair_id).first() if repair_id else None,
                        note=note,
                        reference=f"manual:{action}",
                    )
                except ValidationError as exc:
                    messages.error(request, "; ".join(exc.messages))
                else:
                    messages.success(request, "گردش انبار با ثبت موجودی قبل و بعد انجام شد.")
                return redirect("repairs:inventory")
            messages.error(request, "تعداد گردش انبار باید بیشتر از صفر باشد.")
            return redirect("repairs:inventory")
            if qty > 0:
                unit_price = (normalize_money(request.POST.get("unit_price")) if can_view_private_prices else Decimal("0")) or part.avg_buy_price
                repair_id = request.POST.get("repair") or None
                note = request.POST.get("note", "").strip()
                kind_map = {"stock_in": "in", "stock_out": "out", "stock_use": "use", "stock_adjust": "adjust"}
                kind = kind_map[action]
                if kind in {"out", "use"} and qty > (part.quantity or Decimal("0")):
                    messages.error(request, "تعداد خروج یا مصرف نمی‌تواند بیشتر از موجودی فعلی باشد.")
                    return redirect("repairs:inventory")
                if action == "stock_in":
                    old_qty = part.quantity or Decimal("0")
                    old_value = old_qty * (part.avg_buy_price or Decimal("0"))
                    new_value = qty * unit_price
                    part.quantity = old_qty + qty
                    if part.quantity > 0 and unit_price > 0:
                        part.avg_buy_price = (old_value + new_value) / part.quantity
                elif action == "stock_adjust":
                    qty = qty
                    part.quantity = qty
                else:
                    part.quantity = max_zero((part.quantity or Decimal("0")) - qty)
                part.save(update_fields=["quantity", "avg_buy_price", "updated_at"])
                InventoryMovement.objects.create(part=part, repair_id=repair_id, kind=kind, quantity=qty, unit_price=unit_price, note=note)
        if action not in {
            "category_create", "category_update", "category_deactivate",
            "inventory_return_create", "inventory_return_resolve",
        }:
            messages.success(request, "تغییرات انبار با موفقیت ثبت شد.")
        return redirect("repairs:inventory")

    q = (request.GET.get("q") or "").strip()
    status = request.GET.get("status") or "active"
    category_filter = request.GET.get("category") or ""
    quality_filter = request.GET.get("quality") or ""
    color_filter = request.GET.get("color") or ""
    sort_key = (request.GET.get("sort") or "updated").strip()
    sort_options = {
        "updated": ("-updated_at", "-id"),
        "newest": ("-created_at", "-id"),
        "name": ("master_item__name", "legacy_name", "id"),
        "stock_high": ("-quantity", "master_item__name"),
        "stock_low": ("quantity", "master_item__name"),
        "sale_high": ("-sale_price", "master_item__name"),
    }
    parts = InventoryPart.objects.select_related("master_item", "legacy_category", "seller").annotate(
        master_name_compact=compact_db_expression("master_item__name"),
        master_models_compact=compact_db_expression("master_item__compatible_models"),
        selected_model_compact=compact_db_expression("selected_device_model"),
        legacy_name_compact=compact_db_expression("legacy_name"),
    ).order_by(*sort_options.get(sort_key, sort_options["updated"]))
    if status == "inactive":
        parts = parts.filter(is_active=False)
    else:
        parts = parts.filter(is_active=True)
    if category_filter:
        parts = parts.filter(master_item__category=category_filter)
    if quality_filter:
        parts = parts.filter(Q(master_item__part_quality=quality_filter) | Q(legacy_quality=quality_filter))
    if color_filter == "colorable":
        parts = parts.filter(master_item__has_color_variant=True)
    elif color_filter == "plain":
        parts = parts.filter(master_item__has_color_variant=False)
    if q:
        compact_q = compact_search_value(q)
        parts = parts.filter(
            Q(master_item__name__icontains=q)
            | Q(master_item__code__icontains=q)
            | Q(master_item__compatible_models__icontains=q)
            | Q(master_item__compatible_brands__icontains=q)
            | Q(selected_device_brand__icontains=q)
            | Q(selected_device_model__icontains=q)
            | Q(location__icontains=q)
            | Q(serial_number__icontains=q)
            | Q(imei__icontains=only_digits(q))
            | Q(legacy_name__icontains=q)
            | Q(master_name_compact__icontains=compact_q)
            | Q(master_models_compact__icontains=compact_q)
            | Q(selected_model_compact__icontains=compact_q)
            | Q(legacy_name_compact__icontains=compact_q)
        )
    parts_list = list(parts)
    if status == "low":
        parts_list = [p for p in parts_list if p.needs_reorder]
    parts_list = parts_list[:180]
    for part in parts_list:
        part.available_colors = [x.strip() for x in (part.color_options or "").replace("،", ",").split(",") if x.strip()]
        part.quantity_display = money_display(part.quantity)
        part.min_stock_display = money_display(part.min_stock)
        part.avg_buy_price_display = money_display(part.avg_buy_price)
        part.sale_price_display = money_display(part.sale_price)
        part.stock_value_display = money_display(part.stock_value)
    movements = InventoryMovement.objects.select_related("part", "repair").order_by("-created_at")[:80]
    return_cases = InventoryReturn.objects.select_related(
        "part", "supplier_party", "source_invoice_line", "source_invoice_line__invoice",
    ).filter(marketplace_offer__isnull=True).order_by("-requested_at", "-id")[:80]
    stats_parts = InventoryPart.objects.filter(is_active=True)
    low_count = sum(1 for p in stats_parts if p.needs_reorder)
    total_value = sum((p.stock_value for p in stats_parts), Decimal("0"))
    return render(request, "repairs/inventory.html", {
        "parts": parts_list,
        "movements": movements,
        "categories": platform_categories,
        "platform_categories": platform_categories,
        "platform_part_items": platform_part_items,
        "device_brands": platform_device_brands,
        "device_models": platform_device_models,
        "sellers": seller_queryset,
        "supplier_parties": AccountParty.objects.filter(kind__in=["internal_seller", "company"]).order_by("name"),
        "return_cases": return_cases,
        "return_reason_choices": InventoryReturn.REASONS,
        "repairs": Repair.objects.select_related("device", "device__customer").exclude(status__in=["delivered"]).order_by("-created_at")[:80],
        "quality_choices": [(name, name) for name in PlatformCatalogItem.objects.filter(item_type="part_quality", is_active=True).order_by("sort_order", "name").values_list("name", flat=True)],
        "inventory_quality_choices": InventoryPart.QUALITY,
        "platform_part_colors": PlatformCatalogItem.objects.filter(item_type="device_color", is_active=True).order_by("sort_order", "name"),
        "can_view_private_prices": can_view_private_prices,
        "filters": {"q": q, "status": status, "category": category_filter, "quality": quality_filter, "color": color_filter, "sort": sort_key},
        "stats": {
            "active_count": stats_parts.count(),
            "low_count": low_count,
            "total_value_display": money_display(total_value) if can_view_private_prices else "محرمانه",
            "movement_count": InventoryMovement.objects.count(),
            "category_count": InventoryCategory.objects.filter(is_active=True).count(),
        }
    })

@login_required(login_url="/login/")
def inventory_returns(request):
    """Create sales returns strictly from a sold invoice line.

    A returned line can either become sellable stock again or be transferred to
    scrap. Scrap never increases on-hand stock and its full sales value is
    recorded as seller loss.
    """
    if request.method == "POST":
        if not panel_capabilities_for_user(request.user).get("finance", False):
            return HttpResponseForbidden("ثبت مرجوعی مالی فقط برای نقش دارای دسترسی مالی و ماژول حسابداری فعال مجاز است.")
        source_line_id = request.POST.get("source_line")
        quantity = normalize_money(request.POST.get("quantity"))
        disposition = request.POST.get("disposition") or ""
        reason = request.POST.get("reason") or "other"
        reason_note = normalize_digits(request.POST.get("reason_note", "")).strip()
        refund_method = request.POST.get("refund_method") or "cash"
        bank_id = request.POST.get("bank") or None
        if disposition not in {"restock", "scrap"}:
            messages.error(request, "نحوه تعیین تکلیف قطعه مرجوعی را انتخاب کنید.")
            return redirect("repairs:inventory_returns")
        if reason not in dict(InventoryReturn.REASONS):
            reason = "other"
        if quantity <= 0:
            messages.error(request, "تعداد مرجوعی باید بیشتر از صفر باشد.")
            return redirect("repairs:inventory_returns")
        if refund_method not in {"cash", "card", "transfer", "credit"}:
            messages.error(request, "روش استرداد معتبر نیست.")
            return redirect("repairs:inventory_returns")
        refund_bank = None
        if refund_method in {"card", "transfer"}:
            refund_bank = BankAccount.objects.filter(pk=bank_id, is_active=True).first()
            if not refund_bank:
                messages.error(request, "برای استرداد کارت/حواله، حساب بانکی فعال همان فضای کاری را انتخاب کنید.")
                return redirect("repairs:inventory_returns")
        elif bank_id:
            messages.error(request, "برای استرداد نقدی یا بستانکاری مشتری نباید حساب بانکی انتخاب شود.")
            return redirect("repairs:inventory_returns")
        bank_id = refund_bank.pk if refund_bank else None

        with transaction.atomic():
            source_line = get_object_or_404(
                InventoryInvoiceLine.objects.select_for_update().select_related("invoice", "invoice__party", "part"),
                pk=source_line_id,
                invoice__document_type="sale",
            )
            returned = InventoryReturn.objects.select_for_update().filter(
                flow_type="sale",
                source_invoice_line=source_line,
            ).exclude(status="rejected").aggregate(total=Sum("quantity"))["total"] or Decimal("0")
            available = (source_line.quantity or Decimal("0")) - returned
            if quantity > available:
                messages.error(request, f"حداکثر تعداد قابل مرجوعی برای این ردیف {available} است.")
                return redirect("repairs:inventory_returns")

            if refund_method == "credit" and not source_line.invoice.party_id:
                messages.error(request, "برای ثبت بستانکاری مرجوعی، فاکتور فروش باید طرف حساب داشته باشد.")
                return redirect("repairs:inventory_returns")

            amount = quantity * (source_line.unit_price or Decimal("0"))
            return_invoice = InventoryInvoice.objects.create(
                document_type="sale_return",
                party=source_line.invoice.party,
                document_date=format_jalali_date(timezone.localtime(timezone.now())),
                subtotal=amount,
                total_amount=amount,
                description=f"مرجوعی از فاکتور فروش {source_line.invoice.number}",
                terms="تعیین تکلیف: بازگشت به انبار" if disposition == "restock" else "تعیین تکلیف: انتقال به ضایعات و ثبت زیان فروشنده",
                created_by=request.user,
            )
            return_line = InventoryInvoiceLine.objects.create(
                invoice=return_invoice,
                part=source_line.part,
                source_line=source_line,
                description=source_line.description,
                material_details=source_line.material_details,
                delivery_date=return_invoice.document_date,
                quantity=quantity,
                unit_price=source_line.unit_price,
                line_total=amount,
                color_breakdown=source_line.color_breakdown or {},
            )
            case = InventoryReturn.objects.create(
                flow_type="sale",
                part=source_line.part,
                source_invoice_line=source_line,
                return_invoice=return_invoice,
                supplier_party=source_line.invoice.party,
                quantity=quantity,
                amount=amount,
                loss_amount=amount if disposition == "scrap" else Decimal("0"),
                reason=reason,
                reason_note=reason_note,
                status="completed",
                resolution="return_to_stock" if disposition == "restock" else "refund",
                disposition=disposition,
                stock_restored=disposition == "restock",
                requested_by=request.user,
                resolved_by=request.user,
                resolved_at=timezone.now(),
            )
            return_color = next(iter(source_line.color_breakdown or {}), "")
            if disposition == "restock":
                post_stock_movement(
                    source_line.part,
                    kind="return",
                    quantity=quantity,
                    unit_price=source_line.part.avg_buy_price,
                    actor=request.user,
                    note=f"مرجوعی فروش از سند {source_line.invoice.number}",
                    reference=return_invoice.number,
                    inventory_invoice=return_invoice,
                    color=return_color,
                )
            else:
                locked_part = InventoryPart.objects.select_for_update().get(pk=source_line.part_id)
                InventoryMovement.objects.create(
                    part=locked_part,
                    kind="scrap",
                    quantity=quantity,
                    unit_price=source_line.unit_price,
                    note=f"ضایعات ناشی از مرجوعی فروش {source_line.invoice.number}",
                    inventory_invoice=return_invoice,
                    stock_before=locked_part.quantity,
                    stock_after=locked_part.quantity,
                    created_by=request.user,
                    reference=return_invoice.number,
                    color=return_color,
                )
            try:
                FinancialTransaction.objects.create(
                    kind="sale_return",
                    amount=amount,
                    method=refund_method,
                    party=source_line.invoice.party,
                    bank_id=bank_id,
                    inventory_invoice=return_invoice,
                    description=("استرداد فروش و انتقال قطعه به ضایعات" if disposition == "scrap" else "استرداد فروش و بازگشت قطعه به انبار"),
                    document_date=return_invoice.document_date,
                    document_number=return_invoice.number,
                    settlement_group=return_invoice.settlement_group,
                )
            except (ValidationError, IntegrityError) as exc:
                transaction.set_rollback(True)
                messages.error(request, "مرجوعی ثبت نشد و همه تغییرات موجودی برگشت خورد: " + " ".join(getattr(exc, "messages", []) or [str(exc)]))
                return redirect("repairs:inventory_returns")
        messages.success(request, f"سند مرجوعی {return_invoice.number} ثبت و تعیین تکلیف شد.")
        return redirect("billing:inventory_invoice", invoice_id=return_invoice.id)

    q = normalize_digits(request.GET.get("q", "")).strip()
    invoices = InventoryInvoice.objects.filter(document_type="sale").select_related("party").prefetch_related("lines", "lines__part")
    if q:
        invoices = invoices.filter(
            Q(number__icontains=q)
            | Q(party__name__icontains=q)
            | Q(party__phone__icontains=only_digits(q))
            | Q(lines__description__icontains=q)
            | Q(lines__part__legacy_name__icontains=q)
            | Q(lines__part__master_item__name__icontains=q)
        ).distinct()
    invoices = list(invoices.order_by("-transaction_date", "-id")[:60])
    for invoice in invoices:
        usable_lines = []
        for line in invoice.lines.all():
            returned = InventoryReturn.objects.filter(
                flow_type="sale", source_invoice_line=line,
            ).exclude(status="rejected").aggregate(total=Sum("quantity"))["total"] or Decimal("0")
            line.returned_quantity = returned
            line.returnable_quantity = max((line.quantity or Decimal("0")) - returned, Decimal("0"))
            if line.returnable_quantity > 0:
                usable_lines.append(line)
        invoice.returnable_lines = usable_lines
    cases = InventoryReturn.objects.filter(flow_type="sale").select_related(
        "part", "source_invoice_line__invoice", "return_invoice", "supplier_party",
    ).order_by("-requested_at")[:80]
    return render(request, "repairs/inventory_returns.html", {
        "invoices": invoices,
        "return_cases": cases,
        "q": q,
        "reason_choices": InventoryReturn.REASONS,
        "banks": BankAccount.objects.filter(is_active=True).order_by("name"),
    })

@login_required(login_url="/login/")
def inventory_reports(request):
    period = request.GET.get("period") or "30"
    try:
        days = int(period)
    except (TypeError, ValueError):
        days = 30
    since = timezone.now() - timedelta(days=max(1, min(days, 3650)))
    parts = list(InventoryPart.objects.filter(is_active=True).select_related("master_item", "legacy_category").order_by("legacy_name"))
    movements = InventoryMovement.objects.filter(created_at__gte=since)
    movement_totals = {row["kind"]: row["total"] or Decimal("0") for row in movements.values("kind").annotate(total=Sum("quantity"))}
    invoice_totals = {row["document_type"]: row["total"] or Decimal("0") for row in InventoryInvoice.objects.filter(transaction_date__gte=since.date()).values("document_type").annotate(total=Sum("total_amount"))}
    stock_value = sum((p.stock_value for p in parts), Decimal("0"))
    low_parts = [p for p in parts if p.needs_reorder]
    return_cases = InventoryReturn.objects.filter(
        flow_type="sale", requested_at__gte=since
    ).select_related(
        "part", "source_invoice_line", "source_invoice_line__invoice",
        "source_invoice_line__invoice__party", "return_invoice",
    ).order_by("-requested_at", "-id")
    loss_returns = return_cases.filter(disposition="scrap", loss_amount__gt=0)
    scrap_loss = loss_returns.aggregate(total=Sum("loss_amount"))["total"] or Decimal("0")
    return_amount = return_cases.aggregate(total=Sum("amount"))["total"] or Decimal("0")
    return render(request, "repairs/inventory_reports.html", {
        "parts": parts,
        "low_parts": low_parts[:50],
        "recent_movements": movements.select_related("part", "inventory_invoice")[:100],
        "movement_totals": movement_totals,
        "invoice_totals": invoice_totals,
        "stock_value": stock_value,
        "scrap_loss": scrap_loss,
        "return_amount": return_amount,
        "return_rows": return_cases[:100],
        "loss_return_rows": loss_returns[:100],
        "return_stats": {
            "count": return_cases.count(),
            "restock_count": return_cases.filter(disposition="restock").count(),
            "scrap_count": loss_returns.count(),
        },
        "period": str(days),
        "stats": {
            "part_count": len(parts),
            "total_quantity": sum((p.quantity or Decimal("0") for p in parts), Decimal("0")),
            "low_count": len(low_parts),
            "out_count": sum(1 for p in parts if (p.quantity or 0) <= 0),
        },
    })

__all__ = ['part_should_have_color', 'default_part_colors', 'inventory_management', 'inventory_returns', 'inventory_reports']
