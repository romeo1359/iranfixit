"""Repair intake and workshop profile views.

Generated from the former monolithic ``repairs.views`` module.
"""

from .view_support import *
from .imei_views import *
from .repair_services import *
from .inventory_views import *
from saas.analytics.catalog import resolve_catalog_item, validate_catalog_reference
from billing.date_utils import parse_accounting_date
from billing.models import BankAccount, CardReader, CashBox, FinancialTransaction, FiscalYear, Invoice
from billing.services.ledger import post_financial_transaction
from django.db.models import Case, Count, IntegerField, Value, When
import logging
import re


logger = logging.getLogger(__name__)

@transaction.atomic
def repair_create(request):
    if request.method == "POST":
        wants_json = "application/json" in (request.headers.get("Accept") or "")
        requested_devices, payload_error = parse_extra_device_records(
            request.POST,
            request.POST.get("device_brand", ""),
            request.POST.get("device_model", ""),
            request.POST.get("reported_issue", ""),
            request.POST.get("accessories", ""),
            request.POST.get("repair_type", ""),
        )
        requested_count = 1 + len(requested_devices)
        if getattr(request, "organization", None):
            limit_state = repair_acceptance_limit_state(
                request.organization, requested_count=requested_count, lock=True
            )
            if not limit_state.get("allowed"):
                remaining = limit_state.get("remaining")
                limit = limit_state.get("limit", 0)
                used = limit_state.get("used", 0)
                message = (
                    f"سهمیه پذیرش این ماه کافی نیست. از سقف {limit} پذیرش، "
                    f"{used} مورد مصرف شده و {remaining} مورد باقی مانده؛ "
                    f"برای این ثبت {requested_count} پذیرش لازم است."
                )
                if wants_json:
                    return JsonResponse({"ok": False, "errors": {"plan": message}}, status=403)
                messages.error(request, message)
                return render_repair_create(request, errors={"plan": message}, form_data=request.POST)
        errors = validate_repair_payload(request.POST)
        has_extra_devices = bool(request.POST.get("extra_devices_payload") or request.POST.get("extra_devices_text"))
        if has_extra_devices and not (
            request.user.is_superuser or has_module_access(panel_organization_for_feature(request.user, request), "multi-device-acceptance")
        ):
            errors["extra_devices_text"] = "برای ثبت چند دستگاه برای یک مشتری، ماژول پذیرش چند دستگاه باید از کاتالوگ خریداری و فعال شود."
        if payload_error:
            errors["extra_devices_text"] = payload_error
        for uploaded_file in request.FILES.getlist("intake_images"):
            upload_error = validate_image_upload(uploaded_file)
            if upload_error:
                errors["intake_images"] = upload_error
                break
        submitted_repair_type = bounded_device_text(request.POST.get("repair_type", "").strip(), 100)
        with public_schema_context():
            active_device_type_names = list(
                PlatformCatalogItem.objects.filter(item_type="device_type", is_active=True)
                .order_by("sort_order", "name")
                .values_list("name", flat=True)
            )
        canonical_submitted_repair_type = match_active_device_type(submitted_repair_type, active_device_type_names)
        serial_identifier_mode = device_uses_serial_number(canonical_submitted_repair_type or submitted_repair_type)
        serial_number = normalize_serial_number(request.POST.get("serial_number")) if serial_identifier_mode else ""
        requested_imei = "" if serial_identifier_mode else (IMEI_OFF_VALUE if request.POST.get("imei_unavailable") == "on" else request.POST.get("imei"))
        submitted_imei = "" if serial_identifier_mode else normalize_imei_input(requested_imei)
        stored_imei = normalize_imei_for_storage(submitted_imei)
        if serial_identifier_mode and serial_number:
            active_duplicate = Repair.all_objects.select_related("device").filter(
                device__serial_number__iexact=serial_number,
            ).exclude(status__in=["delivered", "returned"]).order_by("-created_at").first()
            if active_duplicate:
                errors["serial_number"] = f"این SN هنوز در قبض فعال {active_duplicate.code} قرار دارد؛ ابتدا آن پرونده را تحویل یا مرجوع کنید."
        elif stored_imei:
            active_duplicate = Repair.all_objects.select_related("device").filter(
                device__imei=stored_imei,
            ).exclude(status__in=["delivered", "returned"]).order_by("-created_at").first()
            if active_duplicate:
                errors["imei"] = f"این IMEI هنوز در قبض فعال {active_duplicate.code} قرار دارد؛ ابتدا آن پرونده را تحویل یا مرجوع کنید."
        if errors:
            if wants_json:
                return JsonResponse({"ok": False, "errors": errors}, status=400)
            return render_repair_create(request, errors=errors, form_data=request.POST)

        is_colleague = request.POST.get("is_colleague") == "on"
        phone = normalize_phone(request.POST.get("colleague_phone" if is_colleague else "phone"))
        name = request.POST.get("colleague_name" if is_colleague else "customer_name", "").strip()
        gender = request.POST.get("gender", "male").strip()
        imei = submitted_imei
        stored_imei = normalize_imei_for_storage(imei)
        detection_payload = None if serial_identifier_mode else (load_imei_detection_token(
            request.POST.get("imei_detection_token"),
            expected_imei=imei,
        ) if stored_imei else None)
        # The reception form submits only a canonical UUID.  IMEI lookup is
        # advisory: it may warn the operator but can never select or mutate a
        # central catalog model.
        selected_catalog_model = validate_catalog_reference(request.POST.get("device_model_uuid"), "device_model")
        if not selected_catalog_model:
            errors["device_model"] = "مدل فعال را از کاتالوگ مرکزی انتخاب کنید."
            if wants_json:
                return JsonResponse({"ok": False, "errors": errors}, status=400)
            return render_repair_create(request, errors=errors, form_data=request.POST)
        imei_source = (detection_payload or {}).get("source") or "manual"
        brand = selected_catalog_model.parent_name
        model = selected_catalog_model.name
        technical_model_for_device = selected_catalog_model.factory_model_name or model
        marketing_name_for_device = selected_catalog_model.name
        brand = bounded_device_text(brand, 100)
        model = bounded_device_text(model, 100)
        technical_model_for_device = bounded_device_text(technical_model_for_device, 160)
        marketing_name_for_device = bounded_device_text(marketing_name_for_device or model, 160)
        device_model_for_storage = bounded_device_text(marketing_name_for_device or model, 100)
        tac_for_device = stored_imei[:8] if stored_imei and len(stored_imei) >= 8 else ""
        repair_type = canonical_submitted_repair_type or submitted_repair_type
        if selected_catalog_model:
            model_device_type = match_active_device_type(selected_catalog_model.category, active_device_type_names)
            if not model_device_type:
                errors["repair_type"] = (
                    f"مدل «{selected_catalog_model.name}» به نوع دستگاه فعال متصل نیست. "
                    "نوع این مدل را در داده‌های پایه سوپرادمین اصلاح کنید؛ پذیرش خودش داده پایه جدید ایجاد نمی‌کند."
                )
                if wants_json:
                    return JsonResponse({"ok": False, "errors": errors}, status=400)
                return render_repair_create(request, errors=errors, form_data=request.POST)
            if device_type_key(repair_type) != device_type_key(model_device_type):
                errors["repair_type"] = f"این مدل برای نوع دستگاه «{model_device_type}» تعریف شده است؛ نوع دستگاه را مطابق مدل انتخاب کنید."
                if wants_json:
                    return JsonResponse({"ok": False, "errors": errors}, status=400)
                return render_repair_create(request, errors=errors, form_data=request.POST)
        reported_issue = request.POST.get("reported_issue", "").strip()
        accessories = request.POST.get("accessories", "").strip() or "بدون متعلقات"
        appearance = request.POST.get("appearance", "").strip()
        warranty = request.POST.get("warranty", "").strip()
        receipt_type = request.POST.get("receipt_type", "").strip()
        estimate = request.POST.get("estimate", "").strip()
        deposit = request.POST.get("deposit", "").strip()
        receipt_operator = request.POST.get("receipt_operator", "").strip()
        accepted_at = request.POST.get("accepted_at", "").strip()
        accepted_at_initial = request.POST.get("accepted_at_initial", "").strip()
        deposit_amount = normalize_money(deposit)
        deposit_method = (request.POST.get("deposit_method") or "cash").strip()
        deposit_bank = None
        deposit_card_reader = None
        deposit_cash_box = None
        deposit_transaction_date = None
        if deposit_amount > 0:
            if deposit_method not in {"cash", "card", "transfer"}:
                errors["deposit_method"] = "روش دریافت بیعانه معتبر نیست."
            try:
                deposit_transaction_date = parse_accounting_date(accepted_at)
            except ValidationError as exc:
                errors["accepted_at"] = " ".join(exc.messages)
            if deposit_method == "cash":
                deposit_cash_box = CashBox.objects.filter(
                    pk=request.POST.get("deposit_cash_box"), is_active=True
                ).first()
                if not deposit_cash_box:
                    deposit_cash_box = CashBox.objects.filter(is_active=True, is_default=True).first()
                if not deposit_cash_box:
                    errors["deposit_cash_box"] = "برای بیعانه نقدی، صندوق فیزیکی فعال الزامی است."
            elif deposit_method == "card":
                deposit_card_reader = CardReader.objects.filter(
                    pk=request.POST.get("deposit_card_reader"), is_active=True, bank__is_active=True
                ).select_related("bank").first()
                if not deposit_card_reader:
                    errors["deposit_card_reader"] = "برای بیعانه کارت، کارت‌خوان فعال الزامی است."
                else:
                    deposit_bank = deposit_card_reader.bank
            elif deposit_method == "transfer":
                deposit_bank = BankAccount.objects.filter(
                    pk=request.POST.get("deposit_bank"), is_active=True
                ).first()
                if not deposit_bank:
                    errors["deposit_bank"] = "برای بیعانه حواله/کارت‌به‌کارت، حساب بانکی مقصد الزامی است."
            if deposit_transaction_date and FiscalYear.objects.exists() and not FiscalYear.objects.filter(
                status="open", start_date__lte=deposit_transaction_date, end_date__gte=deposit_transaction_date
            ).exists():
                errors["accepted_at"] = "تاریخ پذیرش دارای بیعانه داخل سال مالی باز قرار ندارد."
            if errors:
                if wants_json:
                    return JsonResponse({"ok": False, "errors": errors}, status=400)
                return render_repair_create(request, errors=errors, form_data=request.POST)
        # Each extra handset has its own real deposit and accounting destination.
        # Validate every destination before creating any repair/invoice rows.
        extra_deposit_date = None
        for extra_index, parsed in enumerate(requested_devices, start=2):
            parsed["_deposit_amount"] = normalize_money(parsed.get("deposit"))
            parsed["_deposit_method"] = (parsed.get("deposit_method") or "cash").strip()
            parsed["_deposit_bank"] = None
            parsed["_deposit_card_reader"] = None
            parsed["_deposit_cash_box"] = None
            parsed["_deposit_transaction_date"] = None
            if parsed["_deposit_amount"] <= 0:
                continue
            method = parsed["_deposit_method"]
            prefix = f"بیعانه دستگاه {extra_index}: "
            if method not in {"cash", "card", "transfer"}:
                errors["extra_devices_text"] = prefix + "روش دریافت معتبر نیست."
                break
            try:
                extra_deposit_date = parse_accounting_date(accepted_at)
            except ValidationError as exc:
                errors["accepted_at"] = " ".join(exc.messages)
                break
            parsed["_deposit_transaction_date"] = extra_deposit_date
            if method == "cash":
                try:
                    parsed["_deposit_cash_box"] = CashBox.objects.filter(
                        pk=parsed.get("deposit_cash_box") or None, is_active=True
                    ).first()
                except (TypeError, ValueError):
                    parsed["_deposit_cash_box"] = None
                if not parsed["_deposit_cash_box"]:
                    parsed["_deposit_cash_box"] = CashBox.objects.filter(is_active=True, is_default=True).first()
                if not parsed["_deposit_cash_box"]:
                    errors["extra_devices_text"] = prefix + "صندوق فعال برای دریافت نقدی پیدا نشد."
                    break
            elif method == "card":
                try:
                    parsed["_deposit_card_reader"] = CardReader.objects.filter(
                        pk=parsed.get("deposit_card_reader") or None, is_active=True, bank__is_active=True
                    ).select_related("bank").first()
                except (TypeError, ValueError):
                    parsed["_deposit_card_reader"] = None
                if not parsed["_deposit_card_reader"]:
                    errors["extra_devices_text"] = prefix + "کارت‌خوان فعال را انتخاب کنید."
                    break
                parsed["_deposit_bank"] = parsed["_deposit_card_reader"].bank
            else:
                try:
                    parsed["_deposit_bank"] = BankAccount.objects.filter(
                        pk=parsed.get("deposit_bank") or None, is_active=True
                    ).first()
                except (TypeError, ValueError):
                    parsed["_deposit_bank"] = None
                if not parsed["_deposit_bank"]:
                    errors["extra_devices_text"] = prefix + "حساب بانکی مقصد را انتخاب کنید."
                    break
            if extra_deposit_date and FiscalYear.objects.exists() and not FiscalYear.objects.filter(
                status="open", start_date__lte=extra_deposit_date, end_date__gte=extra_deposit_date
            ).exists():
                errors["extra_devices_text"] = prefix + "تاریخ پذیرش در سال مالی باز نیست."
                break
        if errors:
            if wants_json:
                return JsonResponse({"ok": False, "errors": errors}, status=400)
            return render_repair_create(request, errors=errors, form_data=request.POST)
        password_type = request.POST.get("password_type", "").strip()
        password_value = request.POST.get("password", "").strip()
        extra_notes = request.POST.get("extra_notes", "").strip()
        active_theft_report = None
        if stored_imei:
            active_theft_report = ImeiReport.objects.filter(
                imei=stored_imei, report_type=ImeiReport.THEFT, is_active=True
            ).filter(Q(valid_until__isnull=True) | Q(valid_until__gt=timezone.now())).order_by("-created_at").first()

        defaults = {
            "name": name,
            "gender": gender,
            "is_colleague": is_colleague,
            "shop_name": request.POST.get("shop_name", "").strip() if is_colleague else "",
            "landline": normalize_digits(request.POST.get("landline", "")),
            "second_phone": normalize_phone(request.POST.get("second_phone", "")),
            "postal_code": normalize_digits(request.POST.get("postal_code", "")),
            "address": request.POST.get("address", "").strip(),
            "map_address": request.POST.get("map_address", "").strip() if is_colleague else "",
        }
        # A new intake may reuse a customer's phone, but it is not a profile
        # edit. Keep all existing customer/contact data unchanged here; profile
        # changes belong to the explicit customer edit form.
        customer, _ = Customer.objects.get_or_create(phone=phone, defaults=defaults)
        if is_colleague:
            opening_status = request.POST.get("opening_balance_status", "settled")
            opening_amount = positive_money(request.POST.get("opening_balance_amount"))
            signed_opening = opening_amount if opening_status == "debtor" else -opening_amount if opening_status == "creditor" else Decimal("0")
            # Legacy migrations may legitimately contain multiple AccountParty rows for
            # one phone (for example separate customer/colleague sub-ledgers).  A plain
            # get_or_create(phone=...) raises MultipleObjectsReturned.  Resolve by role
            # first and only create when no compatible party exists.
            # Intake must not repurpose another role's financial account. Keep
            # colleague and customer sub-ledgers independent when both exist.
            party = AccountParty.objects.filter(
                phone=phone,
                kind="colleague",
                external_organization_id__isnull=True,
            ).order_by("id").first()
            if party is None:
                party = AccountParty.objects.create(
                    phone=phone,
                    name=name,
                    kind="colleague",
                    opening_balance=signed_opening,
                )

        canonical_model_uuid = selected_catalog_model.canonical_id
        canonical_model_key = selected_catalog_model.canonical_key or ""

        device_defaults = {
            "device_type": repair_type,
            "brand": brand or repair_type,
            "model": device_model_for_storage,
            "technical_model": technical_model_for_device,
            "marketing_name": marketing_name_for_device or model,
            "tac": tac_for_device,
            "canonical_model_uuid": canonical_model_uuid,
            "canonical_model_key": canonical_model_key,
        }
        if serial_identifier_mode:
            device, _ = Device.objects.get_or_create(
                customer=customer, serial_number=serial_number, defaults={**device_defaults, "imei": None}
            )
        elif not stored_imei:
            # IMEI نامشخص نباید با دستگاه‌های قبلی همان مشتری ادغام شود؛ هر پذیرش یک دستگاه مستقل است.
            device = Device.objects.create(customer=customer, imei=None, serial_number="", **device_defaults)
        else:
            device, _ = Device.objects.get_or_create(
                customer=customer, imei=stored_imei, defaults={**device_defaults, "serial_number": ""}
            )
        changed_fields = []
        desired = {**device_defaults, "serial_number": serial_number if serial_identifier_mode else ""}
        if serial_identifier_mode and device.imei:
            desired["imei"] = None
            desired["tac"] = ""
        for field, value in desired.items():
            if getattr(device, field, "") != value:
                setattr(device, field, value)
                changed_fields.append(field)
        if changed_fields:
            device.save(update_fields=changed_fields)

        problem_parts = [
            f"شناسه دستگاه: {'SN '+serial_number if serial_identifier_mode else 'IMEI '+(stored_imei or 'نامشخص')}",
            f"عیب اعلام شده: {reported_issue}",
            f"لوازم جانبی: {accessories}",
            f"وضعیت ظاهری: {appearance}",
            f"ضمانت بعد از تعمیر: {warranty}",
            f"نوع قبض: {receipt_type}",
            f"ثبت‌کننده قبض: {receipt_operator}",
            f"تاریخ پذیرش: {accepted_at}",
            f"تاریخ پذیرش اولیه سیستم: {accepted_at_initial}",
            f"هزینه تقریبی اعلامی به مشتری: {estimate}",
            f"مبلغ بیعانه: {deposit}",
            f"توضیحات بیشتر: {extra_notes}",
        ]
        repair = Repair.objects.create(
            device=device,
            problem="\n".join(part for part in problem_parts if part.split(": ", 1)[-1]),
            status="repairing",
            repair_result="pending",
            theft_alert_report=active_theft_report,
            theft_alert_acknowledged=bool(active_theft_report and request.POST.get("theft_acknowledged") == "on"),
            theft_alert_acknowledged_at=timezone.now() if active_theft_report and request.POST.get("theft_acknowledged") == "on" else None,
            estimated_customer_cost=normalize_money(estimate),
            estimated_workshop_cost=Decimal("0"),
        )
        if active_theft_report:
            messages.warning(
                request,
                "هشدار: این پذیرش برای IMEI دارای گزارش سرقت فعال ثبت شد و تأیید مسئول پذیرش در سوابق قبض ذخیره گردید.",
            )
        if password_value:
            repair.set_device_password(password_value, password_type)
            repair.save(update_fields=["device_password_type", "device_password_secret", "device_password_updated_at"])

        pending_attachment_count = 0
        for uploaded_file in request.FILES.getlist("intake_images"):
            RepairAttachment.objects.create(
                repair=repair,
                file=uploaded_file,
                kind="intake",
                title="تصویر مستند وضعیت هنگام پذیرش",
                note="ثبت‌شده از فرم پذیرش جدید",
            )
            pending_attachment_count += 1
        if pending_attachment_count:
            messages.info(request, "تصاویر پذیرش ذخیره شدند و بعد از تأیید مدیر برای نمایش فعال می‌شوند.")

        for title in split_issue_titles(reported_issue):
            canonical_issue = resolve_catalog_item("customer_issue", title).item
            RepairIssueCost.objects.get_or_create(
                repair=repair,
                title=title,
                defaults={
                    "canonical_issue_uuid": getattr(canonical_issue, "canonical_id", None),
                    "canonical_issue_key": getattr(canonical_issue, "canonical_key", "") or "",
                },
            )

        # برآورد صرفاً اطلاعات پرونده است؛ اما بیعانه پول واقعی است و باید
        # هم روی Invoice و هم به‌عنوان رویداد Ledger قابل اثبات ثبت شود.
        if deposit_amount:
            invoice, _invoice_created = Invoice.objects.update_or_create(
                repair=repair,
                defaults={"total_cost": Decimal("0"), "deposit_amount": deposit_amount, "is_paid": False},
            )
            deposit_tx, _tx_created = post_financial_transaction(
                organization=getattr(request, "organization", None),
                idempotency_key=f"intake-deposit:{repair.pk}",
                kind="receipt",
                amount=deposit_amount,
                method=deposit_method,
                bank=deposit_bank,
                card_reader=deposit_card_reader,
                cash_box=deposit_cash_box,
                invoice=invoice,
                description=f"بیعانه پذیرش تعمیر {repair.code}",
                document_number=repair.code,
                document_date=accepted_at,
                transaction_date=deposit_transaction_date,
            )
            if invoice.deposit_transaction_id != deposit_tx.pk:
                Invoice.all_objects.filter(pk=invoice.pk).update(deposit_transaction_id=deposit_tx.pk)
                invoice.deposit_transaction_id = deposit_tx.pk

        extra_created = []
        if requested_devices:
            for parsed in requested_devices:
                extra_device_type = match_active_device_type(parsed.get("device_type") or repair_type, active_device_type_names)
                if not extra_device_type:
                    logger.warning("Skipped extra device with inactive type", extra={"device_type": parsed.get("device_type")})
                    continue
                extra_serial_mode = device_uses_serial_number(extra_device_type)
                extra_serial = normalize_serial_number(parsed.get("serial_number")) if extra_serial_mode else ""
                extra_imei = "" if extra_serial_mode else parsed["imei"]
                stored_extra_imei = None if extra_serial_mode else normalize_imei_for_storage(extra_imei)
                extra_detection = None
                if not extra_serial_mode and extra_imei != IMEI_OFF_VALUE:
                    extra_detection = load_imei_detection_token(parsed.get("detection_token"), expected_imei=extra_imei)
                extra_brand = extra_detection["brand"] if extra_detection else parsed["brand"]
                extra_model = (extra_detection["marketing_name"] or extra_detection["technical_model"]) if extra_detection else parsed["model"]
                extra_issue = parsed["issue"]
                extra_accessories = parsed["accessories"]
                extra_appearance = parsed.get("appearance") or appearance
                if not extra_model and not extra_issue:
                    continue
                extra_marketing = marketing_alias_for_model(extra_brand, extra_model) or decorate_model_with_alias(extra_brand, extra_model)
                extra_tac = stored_extra_imei[:8] if stored_extra_imei and len(stored_extra_imei) >= 8 else ""
                extra_canonical_model = None
                if not (extra_detection or {}).get("canonical_model_uuid"):
                    extra_canonical_model = resolve_catalog_item(
                        "device_model", extra_marketing or extra_model,
                        parent_name=extra_brand, technical_name=extra_model,
                    ).item
                extra_device = Device.objects.create(
                    customer=customer,
                    imei=stored_extra_imei,
                    serial_number=extra_serial,
                    device_type=bounded_device_text(extra_device_type or repair_type, 80),
                    brand=extra_brand or repair_type,
                    model=extra_marketing or extra_model or "مدل نامشخص",
                    technical_model=extra_model or "",
                    marketing_name=extra_marketing or extra_model or "",
                    tac=extra_tac,
                    canonical_model_uuid=(extra_detection or {}).get("canonical_model_uuid") or getattr(extra_canonical_model, "canonical_id", None),
                    canonical_model_key=(extra_detection or {}).get("canonical_model_key") or getattr(extra_canonical_model, "canonical_key", "") or "",
                )
                identifier_text = f"SN {extra_serial}" if extra_serial_mode else f"IMEI {stored_extra_imei or 'نامشخص'}"
                extra_problem_parts = [
                    f"عیب اعلام شده: {extra_issue}",
                    f"لوازم جانبی: {extra_accessories}",
                    f"نوع دستگاه: {extra_device_type}",
                    f"شناسه دستگاه: {identifier_text}",
                    f"وضعیت ظاهری: {extra_appearance}",
                    f"ضمانت بعد از تعمیر: {warranty}",
                    f"نوع قبض: {receipt_type}",
                    f"ثبت‌شده همزمان با قبض مادر: {repair.code}",
                    f"توضیحات بیشتر: {extra_notes}",
                ]
                extra_repair = Repair.objects.create(
                    device=extra_device,
                    problem="\n".join(part for part in extra_problem_parts if part.split(": ", 1)[-1]),
                    status="repairing",
                    repair_result="pending",
                    estimated_customer_cost=normalize_money(parsed.get("estimate")),
                    estimated_workshop_cost=Decimal("0"),
                )
                if parsed.get("password"):
                    extra_repair.set_device_password(parsed["password"], parsed.get("password_type", ""))
                    extra_repair.save(update_fields=["device_password_type", "device_password_secret", "device_password_updated_at"])
                for title in split_issue_titles(extra_issue):
                    canonical_issue = resolve_catalog_item("customer_issue", title).item
                    RepairIssueCost.objects.get_or_create(
                        repair=extra_repair,
                        title=title,
                        defaults={
                            "canonical_issue_uuid": getattr(canonical_issue, "canonical_id", None),
                            "canonical_issue_key": getattr(canonical_issue, "canonical_key", "") or "",
                        },
                    )
                extra_deposit_amount = parsed.get("_deposit_amount") or Decimal("0")
                if extra_deposit_amount > 0:
                    extra_invoice, _extra_invoice_created = Invoice.objects.update_or_create(
                        repair=extra_repair,
                        defaults={"total_cost": Decimal("0"), "deposit_amount": extra_deposit_amount, "is_paid": False},
                    )
                    extra_deposit_tx, _extra_tx_created = post_financial_transaction(
                        organization=getattr(request, "organization", None),
                        idempotency_key=f"intake-deposit:{extra_repair.pk}",
                        kind="receipt",
                        amount=extra_deposit_amount,
                        method=parsed["_deposit_method"],
                        bank=parsed.get("_deposit_bank"),
                        card_reader=parsed.get("_deposit_card_reader"),
                        cash_box=parsed.get("_deposit_cash_box"),
                        invoice=extra_invoice,
                        description=f"بیعانه پذیرش تعمیر {extra_repair.code}",
                        document_number=extra_repair.code,
                        document_date=accepted_at,
                        transaction_date=parsed.get("_deposit_transaction_date"),
                    )
                    if extra_invoice.deposit_transaction_id != extra_deposit_tx.pk:
                        Invoice.all_objects.filter(pk=extra_invoice.pk).update(deposit_transaction_id=extra_deposit_tx.pk)
                extra_created.append(extra_repair)
                if extra_detection:
                    try:
                        persist_imei_identity_after_acceptance(extra_detection, organization=getattr(request, "organization", None))
                    except Exception:
                        logger.exception("Failed to persist extra-device IMEI identity", extra={"imei": extra_imei})

        # One acceptance notification for the customer, with each handset's
        # independently generated tracking code and short tracking path.
        all_accepted_repairs = [repair, *extra_created]
        if receipt_type != "فقط چاپی":
            receipt_codes = "، ".join(item.code for item in all_accepted_repairs if item.code)
            receipt_links = "، ".join(customer_review_path(item) for item in all_accepted_repairs)
            is_multi_device = len(all_accepted_repairs) > 1
            queued_receipt_sms = queue_sms_from_template(
                request,
                repair,
                "repair_received_multi" if is_multi_device else "repair_received",
                kind="repair_received_sms",
                force=True,
                context_extra={
                    "device_count": str(len(all_accepted_repairs)),
                    "repair_code": receipt_codes if not is_multi_device else repair.code,
                    "repair_codes": receipt_codes,
                    "short_link": receipt_links,
                },
            )
            if queued_receipt_sms:
                messages.info(request, "یک پیامک پذیرش شامل شماره‌های پیگیری جداگانهٔ همهٔ دستگاه‌ها ارسال می‌شود.")
            else:
                messages.warning(request, "پذیرش ثبت شد اما قالب پیامک پذیرش فعال یا کامل نیست.")

        if imei != IMEI_OFF_VALUE and len(imei) == 15:
            try:
                pending_identity = remember_manual_identity_for_review(
                    imei[:8], brand, model, model, sample_imei=imei
                )
                transaction.on_commit(
                    lambda: cache_identity(
                        imei,
                        {
                            "brand": brand,
                            "technical_model": model,
                            "marketing_name": model,
                            "origin_source": "pending_review",
                            "trusted": False,
                        },
                        l2_ttl=3600,
                    )
                )
                if pending_identity:
                    messages.info(request, "مدل انتخاب‌شده برای این IMEI پس از ثبت پذیرش جهت بازبینی مخزن ذخیره شد.")
            except Exception:
                logger.exception("Failed to persist manual IMEI identity for review", extra={"imei": imei})
        elif imei == IMEI_OFF_VALUE or serial_identifier_mode:
            # Manual/SN reception data belongs to this repair only. Reception must never
            # create or activate a Superadmin catalog brand/model as a side effect.
            pass

        if extra_created:
            if wants_json:
                return JsonResponse({
                    "ok": True,
                    "repair_id": repair.id,
                    "repair_code": repair.code,
                    "repair_codes": [item.code for item in all_accepted_repairs if item.code],
                    "extra_count": len(extra_created),
                    "redirect_url": f"{reverse('repairs:list')}?status=repairing",
                })
            messages.success(request, f"{len(extra_created) + 1} پذیرش برای یک مشتری ثبت شد.")
            return redirect(f"{reverse('repairs:list')}?status=repairing")

        if receipt_type == "فقط پیامکی":
            if wants_json:
                return JsonResponse({
                    "ok": True,
                    "repair_id": repair.id,
                    "repair_code": repair.code,
                    "redirect_url": f"{reverse('repairs:list')}?status=repairing",
                })
            messages.success(request, f"پذیرش {repair.code} ثبت شد. نوع قبض: فقط پیامکی")
            return redirect(f"{reverse('repairs:list')}?status=repairing")
        if wants_json:
            return JsonResponse({
                "ok": True,
                "repair_id": repair.id,
                "repair_code": repair.code,
                "redirect_url": reverse("repairs:receipt_print", args=[repair.id]),
            })
        return redirect("repairs:receipt_print", repair_id=repair.id)

    return render_repair_create(request)

def render_repair_create(request, errors=None, form_data=None):
    is_fresh_reception = request.method == "GET" and form_data is None
    acceptance_organization = getattr(request, "organization", None)
    acceptance_limit_state = repair_acceptance_limit_state(acceptance_organization) if acceptance_organization else None
    try:
        # Platform catalog entries live in the public schema. Reception views
        # are tenant-scoped, so this read must explicitly switch schemas or the
        # issue/brand/accessory catalog silently renders empty for workshops.
        with public_schema_context():
            catalog_items = list(
                PlatformCatalogItem.objects.filter(
                    is_active=True,
                    item_type__in=("device_brand", "device_type", "device_model", "customer_issue", "accessory", "device_color"),
                ).only(
                    "item_type", "name", "category", "sort_order", "parent_name",
                    "canonical_id", "canonical_key", "factory_model_name", "image_file", "image_url",
                ).order_by("category", "sort_order", "name")
            )
    except Exception:
        catalog_items = []
    catalog_brands = [item.name for item in catalog_items if item.item_type == "device_brand"]
    active_device_type_names = [
        item.name for item in catalog_items if item.item_type == "device_type" and item.name
    ]
    device_type_model_counts = {name: 0 for name in active_device_type_names}
    for item in catalog_items:
        if item.item_type != "device_model":
            continue
        canonical_device_type = match_active_device_type(item.category, active_device_type_names)
        if not canonical_device_type:
            continue
        device_type_model_counts[canonical_device_type] = device_type_model_counts.get(canonical_device_type, 0) + 1
    # Models and images are loaded on demand from the authenticated catalogue
    # endpoint. Embedding every model/TAC identity in the reception HTML made
    # the initial document unnecessarily large and delayed first interaction.
    # Reception device types are controlled exclusively by the public catalog.
    # Never inject hard-coded types here: disabling/removing a type in Superadmin
    # must take effect immediately in every workshop intake form.
    device_types = list(active_device_type_names)
    device_type_options = [
        {
            "name": name,
            "serial_mode": device_uses_serial_number(name),
            "model_count": device_type_model_counts.get(name, 0),
        }
        for name in device_types
    ]
    brand_priority = ["SAMSUNG", "APPLE", "XIAOMI", "POCO", "HUAWEI", "NOKIA"]
    brand_rank = {name: index for index, name in enumerate(brand_priority)}
    brands = sorted(
        {x for x in catalog_brands if x},
        key=lambda value: (brand_rank.get(value.strip().upper(), len(brand_priority)), value.casefold()),
    )
    issue_popularity = dict(
        RepairIssueCost.objects.exclude(title="")
        .values_list("title")
        .annotate(total=Count("id"))
        .values_list("title", "total")
    )
    issue_map = {}
    for item in catalog_items:
        if item.item_type == "customer_issue":
            issue_map.setdefault(item.category or "سایر عیوب", []).append(item.name)
    if issue_map:
        issue_categories_payload = [
            {"key": re.sub(r"\W+", "-", category).strip("-") or "issue", "title": category, "items": sorted(names, key=lambda name: (-issue_popularity.get(name, 0), name))}
            for category, names in issue_map.items()
        ]
    else:
        issue_categories_payload = []
    accessory_names = [item.name for item in catalog_items if item.item_type == "accessory"]
    accessory_counts = {}
    if accessory_names:
        expressions = {
            f"accessory_{index}": Count(
                Case(When(problem__icontains=name, then=Value(1)), output_field=IntegerField())
            )
            for index, name in enumerate(accessory_names)
        }
        aggregate = Repair.objects.aggregate(**expressions)
        accessory_counts = {name: aggregate.get(f"accessory_{index}") or 0 for index, name in enumerate(accessory_names)}
    accessory_payload = sorted(accessory_names, key=lambda name: (-accessory_counts.get(name, 0), name))
    color_payload = [item.name for item in catalog_items if item.item_type == "device_color"]
    return render(
        request,
        "repairs/create.html",
        {
            "customers": Customer.objects.order_by("name"),
            "recent_repairs": Repair.objects.select_related("device", "device__customer").order_by("-created_at")[:5],
            "total": Repair.objects.count(),
            "in_progress": Repair.objects.exclude(status__in=["done", "delivered"]).count(),
            "done": Repair.objects.filter(status="done").count(),
            "errors": errors or {},
            "form_data": form_data or {},
            "deposit_has_amount": normalize_money((form_data or {}).get("deposit", 0)) > 0,
            "is_fresh_reception": is_fresh_reception,
            "device_brands": brands,
            "device_types": device_types,
            "device_type_options": device_type_options,
            "issue_categories_json": json.dumps(issue_categories_payload, ensure_ascii=False),
            "accessory_options_json": json.dumps(accessory_payload, ensure_ascii=False),
            "device_colors_json": json.dumps(color_payload, ensure_ascii=False),
            "workshop_profile": WorkshopProfile.current(),
            "deposit_cash_boxes": CashBox.objects.filter(is_active=True).order_by("-is_default", "title"),
            "deposit_card_readers": CardReader.objects.filter(is_active=True, bank__is_active=True).select_related("bank").order_by("-is_default", "name"),
            "deposit_banks": BankAccount.objects.filter(is_active=True).order_by("name"),
            "ai_repair_guide_enabled": request.user.is_superuser or has_module_access(panel_organization_for_feature(request.user, request), "ai-repair-guide"),
            "multi_device_acceptance_enabled": request.user.is_superuser or has_module_access(panel_organization_for_feature(request.user, request), "multi-device-acceptance"),
            "acceptance_limit_state": acceptance_limit_state or {"used": 0, "limit": 0, "remaining": None},
        },
    )

@login_required(login_url="/login/")
def workshop_profile(request):
    profile = WorkshopProfile.current()
    organization = getattr(request, "organization", None)
    profile_province, profile_city = canonical_iran_location(profile.province, profile.city)
    profile_location_updates = []
    if profile_province and profile.province != profile_province:
        profile.province = profile_province
        profile_location_updates.append("province")
    if profile_city and profile.city != profile_city:
        profile.city = profile_city
        profile_location_updates.append("city")
    if profile_location_updates:
        profile.save(update_fields=[*profile_location_updates, "updated_at"])
    if organization and organization.organization_type == Organization.TYPE_WORKSHOP:
        organization_province, organization_city = canonical_iran_location(
            organization.province, organization.city
        )
        registered_location = {
            "province": organization_province,
            "city": organization_city,
        }
        location_updates = []
        for field, value in registered_location.items():
            if value and getattr(profile, field) != value:
                setattr(profile, field, value)
                location_updates.append(field)
        if location_updates:
            profile.save(update_fields=[*location_updates, "updated_at"])
    provinces, city_map = province_city_choices()

    if request.method == "POST":
        if request.POST.get("form_action") == "set_username":
            username = (request.POST.get("username") or "").strip().lower()
            if not re.fullmatch(r"[a-z][a-z0-9._-]{3,29}", username):
                messages.error(request, "نام کاربری باید ۴ تا ۳۰ نویسه، با حرف انگلیسی شروع شود و فقط شامل حروف انگلیسی، عدد، نقطه، خط تیره یا زیرخط باشد.")
                return redirect("repairs:workshop")

            try:
                with transaction.atomic():
                    user_model = request.user.__class__
                    locked_user = user_model._default_manager.select_for_update().get(pk=request.user.pk)
                    if (locked_user.username or "").strip():
                        messages.error(request, "نام کاربری قبلاً برای این حساب ثبت شده و قابل تغییر نیست.")
                        return redirect("repairs:workshop")
                    if user_model._default_manager.filter(username__iexact=username).exclude(pk=locked_user.pk).exists():
                        messages.error(request, "این نام کاربری قبلاً انتخاب شده است.")
                        return redirect("repairs:workshop")
                    locked_user.username = username
                    locked_user.save(update_fields=["username"])
            except IntegrityError:
                messages.error(request, "این نام کاربری هم‌زمان توسط کاربر دیگری ثبت شد؛ نام دیگری انتخاب کنید.")
                return redirect("repairs:workshop")

            messages.success(request, "نام کاربری شما ثبت شد و دیگر قابل تغییر نیست.")
            return redirect("repairs:workshop")

        province, city = canonical_iran_location(
            request.POST.get("province", ""), request.POST.get("city", "")
        )
        if not province or not city:
            messages.error(request, "انتخاب استان و شهرستان معتبر الزامی است.")
            return redirect("repairs:workshop")
        national_id = optional_national_code(request.POST.get("national_id", ""))
        license_number_raw = normalize_digits(request.POST.get("license_number", "")).strip()

        if not is_valid_optional_national_code(national_id):
            messages.error(request, "کد ملی مالک باید دقیقاً ۱۰ رقم و فقط عدد باشد.")
            return redirect("repairs:workshop")
        if license_number_raw and (not license_number_raw.isdigit() or len(license_number_raw) != 10):
            messages.error(request, "شماره جواز/مجوز باید دقیقاً ۱۰ رقم و فقط عدد باشد.")
            return redirect("repairs:workshop")

        logo_upload = request.FILES.get("logo_image")
        cover_upload = request.FILES.get("cover_image")
        for label, uploaded in (("لوگوی تعمیرگاه", logo_upload), ("عکس کاور", cover_upload)):
            error = validate_image_upload(uploaded)
            if error:
                messages.error(request, f"{label}: {error}")
                return redirect("repairs:workshop")

        fields = [
            "name", "brand_name", "owner_name", "economic_code", "license_start_date",
            "mobile", "phone", "support_phone", "email", "website", "address",
            "postal_code", "map_link", "address_from_map", "address_detail", "working_hours",
            "about_workshop",
        ]
        for field in fields:
            setattr(profile, field, normalize_digits(request.POST.get(field, "").strip()))
        profile.about_workshop = profile.about_workshop[:1500]
        media_to_delete = []
        if request.POST.get("clear_logo_image") == "on" and profile.logo_image:
            media_to_delete.append((profile.logo_image.storage, profile.logo_image.name))
            profile.logo_image = ""
            profile.logo_image_status = "none"
        if request.POST.get("clear_cover_image") == "on" and profile.cover_image:
            media_to_delete.append((profile.cover_image.storage, profile.cover_image.name))
            profile.cover_image = ""
            profile.cover_image_status = "none"
        if logo_upload:
            if profile.logo_image:
                media_to_delete.append((profile.logo_image.storage, profile.logo_image.name))
            profile.logo_image = logo_upload
            profile.logo_image_status = "pending" if settings.IS_PRODUCTION else "approved"
        if cover_upload:
            if profile.cover_image:
                media_to_delete.append((profile.cover_image.storage, profile.cover_image.name))
            profile.cover_image = cover_upload
            profile.cover_image_status = "pending" if settings.IS_PRODUCTION else "approved"
        profile.national_id = national_id
        profile.license_number = license_number_raw
        profile.province = province
        profile.city = city
        # Operational settings such as courier, warranty and return deadline are saved from /repairs/settings/.
        profile.address = compact_address(profile.address_from_map, profile.address_detail) or profile.address
        lat_raw = normalize_digits(request.POST.get("map_lat", "")).strip()
        lng_raw = normalize_digits(request.POST.get("map_lng", "")).strip()
        profile.map_lat = lat_raw or None
        profile.map_lng = lng_raw or None
        if profile.map_lat and profile.map_lng and not profile.map_link:
            profile.map_link = f"https://www.google.com/maps?q={profile.map_lat},{profile.map_lng}"
        profile.save()
        if organization and organization.organization_type == Organization.TYPE_WORKSHOP:
            organization.name = profile.brand_name or profile.name or organization.name
            organization.phone = profile.mobile or profile.phone or organization.phone
            organization.email = profile.email or organization.email
            organization.address = profile.address or organization.address
            organization.province = profile.province
            organization.city = profile.city
            organization.postal_code = profile.postal_code or organization.postal_code
            organization.latitude = profile.map_lat
            organization.longitude = profile.map_lng
            organization.save(update_fields=["name", "phone", "email", "address", "province", "city", "postal_code", "latitude", "longitude", "updated_at"])
        # Persist the profile before removing replaced media. A filesystem
        # permission/storage error must not turn a valid profile update into a
        # 500 or leave the database pointing at a file we already deleted.
        for storage, media_name in media_to_delete:
            try:
                storage.delete(media_name)
            except FileNotFoundError:
                pass
            except OSError:
                logger.exception("Could not delete replaced workshop profile media: %s", media_name)
        messages.success(request, "اطلاعات تعمیرگاه ذخیره شد.")
        return redirect("repairs:workshop")

    operational_cards = [
        {"title": "هویت و مجوز", "text": "نام تجاری، مالک، کد ملی/اقتصادی و شماره مجوز برای چاپ و مستندات."},
        {"title": "تماس و ساعات حضور", "text": "شماره‌های رسمی، راه ارتباطی و برنامه حضور نمایش‌داده‌شده در رهگیری مشتری."},
        {"title": "نقشه و آدرس", "text": "آدرس کامل و تمیز از نقشه + جزئیات دستی مثل پلاک و طبقه."},
        {"title": "چاپ و هویت", "text": "اطلاعات ثابت روی قبض، پیش‌فاکتور و رسید تحویل."},
        {"title": "تنظیمات فرآیند", "text": "گارانتی، قوانین پذیرش، پیک و مهلت مرجوعی از منوی تنظیمات کنترل می‌شود."},
    ]
    saas_subscription_state = subscription_state_for(getattr(request, "organization", None))
    completeness_fields = [
        profile.brand_name or profile.name, profile.owner_name, profile.mobile or profile.phone,
        profile.province, profile.city, profile.address, profile.postal_code,
        profile.logo_image, profile.license_number, profile.about_workshop,
    ]
    profile_completeness = round(sum(bool(value) for value in completeness_fields) * 100 / len(completeness_fields))
    return render(request, "repairs/workshop.html", {
        "profile": profile,
        "profile_completeness": profile_completeness,
        "saas_subscription_state": saas_subscription_state,
        "operational_cards": operational_cards,
        "provinces": provinces,
        "city_map": city_map,
        "current_cities": city_map.get(profile.province, []),
        "city_map_json": json.dumps(city_map, ensure_ascii=False),
    })

__all__ = ['repair_create', 'render_repair_create', 'workshop_profile']
