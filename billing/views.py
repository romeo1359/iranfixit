from decimal import Decimal
from datetime import date, timedelta
import re
import tempfile
import uuid
import zipfile
from xml.sax.saxutils import escape as xml_escape

from django.db import IntegrityError, transaction
from django.db.models import Sum, Q, Count, F, Value, DecimalField
from django.db.models.functions import Coalesce, Greatest
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.http import FileResponse, HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST

from repairs.models import RepairIssueCost, InventoryPart, InventoryMovement, WorkshopProfile
from repairs.views import account_party_for_customer, customer_debt_amount, format_jalali_date, normalize_digits, normalize_money, normalize_signed_money, only_digits, party_financial_numbers, queue_account_settled_sms
from customers.models import Customer

from .accounting import invoice_outstanding_amount, synchronize_invoice_credit_balance
from .date_utils import parse_accounting_date
from .models import AccountParty, BankAccount, CardReader, CashBox, CashBoxReconciliation, Check, CheckBook, ExpenseCategory, FinancialDailySummary, FinancialTransaction, FiscalYear, Invoice, InventoryInvoice, InventoryInvoiceLine, IranianBank, PettyCashFund, PaymentGatewaySetting
from .services.balances import ledger_bank_balance, ledger_cash_balance, ledger_petty_balance, live_financial_invoices
from .services.cashboxes import ensure_active_cashbox
from .services.ledger import post_financial_transaction
from .services.checks import (
    bounce_check as bounce_check_service,
    clear_check as clear_check_service,
    issue_check as issue_check_service,
    receive_check as receive_check_service,
    return_bounced_check_to_owner as return_bounced_check_to_owner_service,
    spend_received_check as spend_received_check_service,
    spend_received_check_for_purchase as spend_received_check_for_purchase_service,
)
from .services.summaries import period_summary
from saas.models import MasterItemAdoption, Organization, PersonalPaymentLink, PlatformCatalogItem, PlatformHelpSetting
from saas.services import active_module_codes_for, public_schema_context
from saas.decorators import financial_access_required


VALID_TABS = {"overview", "receipt", "payment", "purchase", "sale", "check", "bank", "cashbox", "petty", "party", "expense"}
ACTION_TO_TAB = {
    "receipt": "receipt",
    "payment": "payment",
    "inventory_purchase": "purchase",
    "inventory_sale": "sale",
    "check": "check",
    "receive_check": "check",
    "issue_check": "check",
    "checkbook": "check",
    "spend_check": "check",
    "mark_check_cashed": "check",
    "bounce_check": "check",
    "return_check_to_owner": "check",
    "bank": "bank",
    "card_reader": "bank",
    "card_reader_default": "bank",
    "bank_sms_default": "bank",
    "cashbox": "cashbox",
    "cashbox_update": "cashbox",
    "cash_transfer": "cashbox",
    "cash_reconcile": "cashbox",
    "petty": "petty",
    "petty_update": "petty",
    "petty_in": "petty",
    "petty_out": "petty",
    "party": "party",
    "expense_category": "expense",
    "expense_category_update": "expense",
    "expense_category_delete": "expense",
    "expense": "expense",
    "personal_payment_link_save": "bank",
}


@financial_access_required
@require_POST
def inventory_part_quick_create(request):
    """Add a catalog item to the current inventory without posting stock.

    Quantity is deliberately kept at zero; the purchase invoice is the source
    document that subsequently receives stock and establishes its cost.
    """
    catalog_id = only_digits(request.POST.get("catalog_item_id"))
    catalog_item = PlatformCatalogItem.objects.filter(
        pk=catalog_id,
        item_type="part_item",
        is_active=True,
    ).first()
    if not catalog_item:
        return JsonResponse({"ok": False, "message": "کالای مرجع انتخاب‌شده معتبر نیست."}, status=400)

    organization = getattr(request, "organization", None)
    financial_backup_settings = {}
    if not organization:
        return JsonResponse({"ok": False, "message": "فضای کاری فعال پیدا نشد."}, status=403)

    with transaction.atomic():
        part = InventoryPart.objects.select_for_update().filter(master_item=catalog_item).first()
        created = part is None
        if created:
            part = InventoryPart.objects.create(
                master_item=catalog_item,
                created_by=request.user,
                legacy_sku=catalog_item.code,
                legacy_name=catalog_item.name,
                legacy_compatible_brands=catalog_item.compatible_brands,
                legacy_compatible_models=catalog_item.compatible_models,
                legacy_has_color_variant=catalog_item.has_color_variant,
                legacy_color_options=catalog_item.color_options,
                selected_device_brand=(request.POST.get("device_brand") or catalog_item.parent_name or "").strip()[:120],
                selected_device_model=(request.POST.get("device_model") or "").strip()[:180],
                selected_color=(request.POST.get("color") or "").strip()[:80],
                location=(request.POST.get("location") or "").strip()[:120],
                min_stock=normalize_money(request.POST.get("min_stock")),
                sale_price=normalize_money(request.POST.get("sale_price")),
                quantity=Decimal("0"),
                avg_buy_price=Decimal("0"),
            )
        elif not part.is_active:
            part.is_active = True
            part.save(update_fields=["is_active", "updated_at"])
        MasterItemAdoption.objects.update_or_create(
            master_item=catalog_item,
            organization=organization,
            defaults={"is_active": True, "selected_by": request.user},
        )

    return JsonResponse({
        "ok": True,
        "created": created,
        "part": {
            "id": part.id,
            "name": part.name,
            "sku": part.sku,
            "label": f"{part.name}{' - ' + part.sku if part.sku else ''} | موجودی: ۰",
            "sale_price": str(part.sale_price or 0),
            "product": part.name,
            "central": True,
            "quality": catalog_item.part_quality,
            "brand": part.selected_device_brand or part.compatible_brands,
            "model": part.selected_device_model or part.compatible_models,
            "category": part.category_title,
            "parent_part": part.name,
            "has_color": bool(part.has_color_variant),
            "color_options": part.color_options or "",
            "selected_color": part.selected_color or "",
        },
    })


@financial_access_required
def inventory_part_search(request):
    """Small server-side inventory picker for installations with large data."""
    query = " ".join(normalize_digits(request.GET.get("q", "")).split())
    parts = InventoryPart.objects.filter(is_active=True).select_related("master_item", "legacy_category")
    if query:
        parts = parts.filter(
            Q(master_item__name__icontains=query)
            | Q(master_item__code__icontains=query)
            | Q(legacy_name__icontains=query)
            | Q(legacy_sku__icontains=query)
            | Q(selected_device_brand__icontains=query)
            | Q(selected_device_model__icontains=query)
        )
    parts = parts.order_by("master_item__name", "legacy_name", "id")[:40]
    return JsonResponse({
        "ok": True,
        "results": [
            {
                "id": part.id,
                "label": f"{part.name}{' - ' + part.sku if part.sku else ''} | موجودی: {part.quantity}",
                "name": part.name,
                "sale_price": str(part.sale_price or 0),
                "brand": part.selected_device_brand or part.compatible_brands,
                "model": part.selected_device_model or part.compatible_models,
                "category": part.category_title,
                "parent_part": part.name,
                "has_color": bool(part.has_color_variant),
                "color_options": part.color_options or "",
            }
            for part in parts
        ],
    })


def money_total(queryset, field):
    return queryset.aggregate(total=Sum(field)).get("total") or Decimal("0")


def invoice_outstanding(invoice):
    return invoice_outstanding_amount(invoice)


def allocate_receipt_to_customer_invoices(party_id, amount):
    """Allocate a receipt to oldest open invoices and return invoice portions.

    The financial receipt rows themselves are created by the caller and linked
    to these invoices.  That linkage is essential: invoice balance and manual
    party-ledger movement must never both reduce the same debt.
    """
    if not party_id or amount <= 0:
        return []
    party = AccountParty.objects.filter(pk=party_id).only("id", "phone", "ledger_only").first()
    # Migrated parties keep their prior-system history for reference only.
    # Their old invoices must never be changed by a new receipt in the live
    # accounting ledger.
    if not party or party.ledger_only or not party.phone:
        return []
    customer = Customer.objects.filter(phone=party.phone).order_by("id").first()
    if not customer:
        return []
    remaining = Decimal(amount)
    allocations = []
    invoices = (
        live_financial_invoices(party.organization_id).select_for_update()
        .filter(repair__device__customer=customer, is_paid=False)
        .select_related("repair")
        .order_by("repair__created_at", "id")
    )
    for invoice in invoices:
        was_paid = invoice.is_paid
        due = invoice_outstanding(invoice)
        if due <= 0:
            invoice.is_paid = True
            invoice.paid_at = invoice.paid_at or timezone.now()
            invoice.save(update_fields=["is_paid", "paid_at"])
            if not was_paid:
                queue_account_settled_sms(None, invoice.repair, invoice=invoice)
            continue
        portion = min(remaining, due)
        if portion <= 0:
            break
        invoice.paid_amount = Decimal(invoice.paid_amount or 0) + portion
        remaining -= portion
        allocations.append((invoice, portion))
        due_after = synchronize_invoice_credit_balance(invoice)
        invoice.is_paid = due_after <= 0
        invoice.paid_at = (invoice.paid_at or timezone.now()) if invoice.is_paid else None
        invoice.save(update_fields=["paid_amount", "credit_amount", "is_paid", "paid_at"])
        if invoice.is_paid and not was_paid:
            queue_account_settled_sms(None, invoice.repair, invoice=invoice)
        if remaining <= 0:
            break
    return allocations


def parse_jalali_due_date(value):
    value = normalize_digits(value or "").strip().replace("-", "/")
    try:
        import jdatetime
        year, month, day = [int(part) for part in value.split("/")[:3]]
        return jdatetime.date(year, month, day).togregorian()
    except Exception:
        return None


def annotate_check_discount_values(checks, monthly_rate, *, base_date=None):
    """Attach read-only discount values based on each party's weighted maturity.

    The source of truth remains the registered received checks.  Applying one
    weighted-average duration to every check in the same party keeps the sum of
    the row values exactly aligned with the party-level ras calculation.
    """
    checks = list(checks or [])
    base_date = base_date or timezone.localdate()
    try:
        rate = max(Decimal("0"), Decimal(str(monthly_rate or 0)))
    except (ArithmeticError, ValueError, TypeError):
        rate = Decimal("0")

    party_ids = {check.party_id for check in checks if check.status == "received" and check.party_id}
    source_checks = list(
        Check.objects.filter(status="received", party_id__in=party_ids)
        .only("id", "party_id", "amount", "due_date", "status")
    ) if party_ids else []
    standalone = [check for check in checks if check.status == "received" and not check.party_id]
    source_checks.extend(standalone)

    groups = {}
    for check in source_checks:
        key = ("party", check.party_id) if check.party_id else ("check", check.id)
        amount = Decimal(check.amount or 0)
        due_date = parse_jalali_due_date(check.due_date)
        days = max(0, (due_date - base_date).days) if due_date else None
        bucket = groups.setdefault(key, {"amount": Decimal("0"), "weighted": Decimal("0")})
        if days is not None and amount > 0:
            bucket["amount"] += amount
            bucket["weighted"] += amount * Decimal(days)

    for check in checks:
        if check.status != "received":
            continue
        key = ("party", check.party_id) if check.party_id else ("check", check.id)
        bucket = groups.get(key) or {}
        valid_amount = bucket.get("amount", Decimal("0"))
        average_days = round(bucket.get("weighted", Decimal("0")) / valid_amount) if valid_amount else 0
        amount = Decimal(check.amount or 0)
        profit = (amount * rate / Decimal("100") * Decimal(average_days) / Decimal("30")).quantize(Decimal("1"))
        check.discount_ras_days = average_days
        check.discount_profit = max(Decimal("0"), profit)
        check.discount_value = max(Decimal("0"), amount - check.discount_profit)
    return checks


def parse_jalali_date(value):
    try:
        return parse_accounting_date(value)
    except ValidationError:
        return None


def accounting_document_date(raw_value):
    document_date = normalize_digits(raw_value or "").strip() or format_jalali_date(timezone.localtime(timezone.now()))
    transaction_date = parse_accounting_date(document_date)
    if FiscalYear.objects.exists() and not FiscalYear.objects.filter(
        status="open", start_date__lte=transaction_date, end_date__gte=transaction_date
    ).exists():
        raise ValidationError("تاریخ سند داخل سال مالی باز قرار ندارد؛ دوره بسته یا خارج از محدوده قابل ثبت نیست.")
    return document_date, transaction_date


def active_financial_bank(bank_id):
    if not bank_id:
        return None
    return BankAccount.objects.filter(pk=bank_id, is_active=True).first()


def active_cash_box(cash_box_id):
    if not cash_box_id:
        return None
    return CashBox.objects.filter(pk=cash_box_id, is_active=True).first()


def financial_date_range(request, active_tab):
    """Bound heavy financial reads before aggregation and pagination."""
    today = timezone.localdate()
    default_period = "month" if active_tab == "overview" else "30"
    period = (request.GET.get("period") or default_period).strip()
    if period == "today":
        start = end = today
    elif period == "7":
        start, end = today - timedelta(days=6), today
    elif period == "30":
        start, end = today - timedelta(days=29), today
    elif period == "previous_month":
        this_month = today.replace(day=1)
        end = this_month - timedelta(days=1)
        start = end.replace(day=1)
    elif period == "custom":
        start = parse_jalali_date(request.GET.get("date_from")) or today - timedelta(days=29)
        end = parse_jalali_date(request.GET.get("date_to")) or today
    else:
        period = "month"
        start, end = today.replace(day=1), today
    if start > end:
        start, end = end, start
    # Interactive pages are intentionally bounded; full-history work belongs
    # to exports/rebuild commands and never to a normal dashboard request.
    if (end - start).days > 366:
        start = end - timedelta(days=366)
    return period, start, end


def open_invoice_metrics(queryset):
    """Return open-invoice amount/count in one DB aggregate, never a Python scan."""
    money = DecimalField(max_digits=20, decimal_places=2)
    zero = Value(Decimal("0"), output_field=money)
    outstanding = Greatest(
        F("total_cost") - F("discount_amount") - F("deposit_amount") - F("paid_amount"),
        zero,
        output_field=money,
    )
    return queryset.filter(is_paid=False).aggregate(
        amount=Coalesce(Sum(outstanding), zero),
        count=Count("id"),
    )


def parse_color_breakdown(value):
    """Parse `black:2, blue:3` (also Persian separators) into decimals."""
    result = {}
    value = normalize_digits(value or "").replace("،", ",").replace("؛", ",")
    for token in value.split(","):
        token = token.strip()
        if not token:
            continue
        pieces = re.split(r"[:：=]", token, maxsplit=1)
        if len(pieces) != 2:
            raise ValueError("برای هر رنگ از قالب «نام رنگ: تعداد» استفاده کنید.")
        color = pieces[0].strip()[:80]
        qty = normalize_money(pieces[1])
        if not color or qty <= 0:
            raise ValueError("نام رنگ و تعداد مثبت آن الزامی است.")
        result[color] = result.get(color, Decimal("0")) + qty
    return result


def redirect_to_tab(action, fallback="receipt"):
    tab = ACTION_TO_TAB.get(action, fallback)
    if tab == "overview":
        return redirect("billing:dashboard")
    return redirect(f"billing:{tab}")


def build_check_bounce_sms(check):
    owner = check.owner_name or (check.party.name if check.party_id else "مشتری گرامی")
    amount = f"{int(check.amount):,}" if check.amount is not None else ""
    due = check.due_date or "-"
    reason = check.return_reason or "عدم وصول/پاس نشدن"
    return f"{owner}، چک شماره {check.number} به مبلغ {amount} تومان با سررسید {due} برگشت خورد. علت: {reason}. لطفاً برای تعیین تکلیف با مجموعه تماس بگیرید."


def ensure_monthly_expenses():
    """Post due monthly expense categories once per Jalali month."""
    try:
        import jdatetime
        today_j = jdatetime.date.fromgregorian(date=timezone.localdate())
        period = f"{today_j.year:04d}{today_j.month:02d}"
        document_date = f"{today_j.year:04d}/{today_j.month:02d}/{min(today_j.day, 30):02d}"
        current_day = today_j.day
    except Exception:
        today = timezone.localdate()
        period = f"{today.year:04d}{today.month:02d}"
        document_date = today.isoformat()
        current_day = today.day
    for category in ExpenseCategory.objects.filter(is_active=True, is_recurring_monthly=True, recurring_amount__gt=0):
        if current_day < max(1, min(category.recurring_day or 1, 28)):
            continue
        document_number = f"AUTO-EXP-{category.pk}-{period}"
        if FinancialTransaction.objects.filter(
            expense_category=category,
            document_number=document_number,
        ).exists():
            continue
        post_financial_transaction(
            organization=category.organization,
            idempotency_key=f"recurring-expense:{category.pk}:{period}",
            expense_category=category,
            document_number=document_number,
            kind="expense",
            amount=category.recurring_amount,
            method="credit",
            description=f"هزینه دوره‌ای ماهانه: {category.title}",
            document_date=document_date,
        )


def get_check_owner_phone(check):
    return (check.party.phone if check.party_id and check.party and check.party.phone else "").strip()


@financial_access_required
def finance_dashboard(request, tab=None):
    active_tab = tab or request.GET.get("tab") or "overview"
    if active_tab not in VALID_TABS:
        active_tab = "receipt"
    ensure_active_cashbox(getattr(request, "organization", None))

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "bank":
            bank_ref_id = request.POST.get("bank_ref") or None
            account_title = normalize_digits(request.POST.get("name", "")).strip()
            bank_id = request.POST.get("bank_id")
            bank_obj = BankAccount.objects.filter(pk=bank_id).first() if bank_id else BankAccount(
                organization=getattr(request, "organization", None)
            )
            bank_ref = IranianBank.objects.filter(id=bank_ref_id).first() if bank_ref_id else bank_obj.bank_ref
            if not account_title:
                messages.error(request, "عنوان حساب بانکی الزامی است.")
                return redirect("billing:bank")
            bank_obj.bank_ref = bank_ref
            bank_obj.name = account_title
            bank_obj.account_number = only_digits(request.POST.get("account_number", ""))
            bank_obj.card_number = only_digits(request.POST.get("card_number", ""))
            bank_obj.opening_balance = normalize_signed_money(request.POST.get("opening_balance"))
            bank_obj.is_active = request.POST.get("is_active") == "on" if bank_id else True
            bank_obj.is_sms_default = request.POST.get("is_sms_default") == "on"
            try:
                bank_obj.save()
            except ValidationError as exc:
                messages.error(request, "حساب بانکی ذخیره نشد: " + " ".join(exc.messages))
                return redirect("billing:bank")
            messages.success(request, "حساب بانکی ذخیره شد.")
        elif action == "personal_payment_link_save":
            organization = getattr(request, "organization", None)
            if not organization:
                messages.error(request, "پنل فعال برای ساخت لینک پرداخت پیدا نشد.")
                return redirect("billing:bank")
            module_codes = set(active_module_codes_for(organization))
            if not ({"accounting", "online-payment"} & module_codes):
                messages.error(request, "برای لینک پرداخت شخصی، ماژول مالی یا پرداخت آنلاین باید فعال باشد.")
                return redirect("billing:bank")
            merchant_id = normalize_digits(request.POST.get("zarinpal_merchant_id", "")).strip().lower()
            link_is_active = request.POST.get("is_active") == "on"
            if merchant_id and not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", merchant_id):
                messages.error(request, "مرچنت‌آیدی زرین‌پال باید UUID معتبر ۳۶ کاراکتری باشد.")
                return redirect("billing:bank")
            if link_is_active and not merchant_id:
                messages.error(request, "برای فعال‌کردن لینک پرداخت اختصاصی، مرچنت‌آیدی زرین‌پال تعمیرگاه الزامی است.")
                return redirect("billing:bank")
            gateway, _ = PaymentGatewaySetting.all_objects.get_or_create(
                organization=organization,
                gateway="zarinpal",
            )
            gateway.merchant_id = merchant_id
            gateway.is_active = bool(merchant_id)
            gateway.is_default = bool(merchant_id)
            gateway.sandbox = request.POST.get("zarinpal_sandbox") == "on"
            gateway.apply_default_endpoints(force=True)
            gateway.full_clean()
            gateway.save()
            title = normalize_digits(request.POST.get("payment_link_title", "")).strip() or "پرداخت آنلاین حساب"
            minimum = normalize_money(request.POST.get("minimum_amount_toman")) or Decimal("10000")
            maximum = normalize_money(request.POST.get("maximum_amount_toman")) or Decimal("500000000")
            if minimum < 1000 or maximum < minimum:
                messages.error(request, "محدوده مبلغ لینک پرداخت معتبر نیست.")
                return redirect("billing:bank")
            with public_schema_context():
                link, _ = PersonalPaymentLink.objects.get_or_create(
                    organization=organization,
                    defaults={"created_by": request.user if request.user.is_authenticated else None},
                )
                link.title = title[:160]
                link.gateway_code = "zarinpal"
                link.minimum_amount_toman = minimum
                link.maximum_amount_toman = maximum
                link.is_active = link_is_active
                link.created_by = link.created_by or (request.user if request.user.is_authenticated else None)
                link.full_clean()
                link.save()
            messages.success(request, "تنظیمات لینک پرداخت شخصی ذخیره شد.")
        elif action == "card_reader":
            bank = BankAccount.objects.filter(id=request.POST.get("bank"), is_active=True).first()
            name = normalize_digits(request.POST.get("name", "")).strip()
            if not bank or not name:
                messages.error(request, "نام کارت‌خوان و حساب بانکی متصل الزامی است.")
                return redirect("billing:bank")
            CardReader.objects.create(
                name=name,
                terminal_code=only_digits(request.POST.get("terminal_code", "")),
                bank=bank,
                is_default=request.POST.get("is_default") == "on",
                is_active=True,
            )
            messages.success(request, "کارت‌خوان و حساب مقصد آن ثبت شد.")
        elif action == "card_reader_default":
            reader = CardReader.objects.filter(pk=request.POST.get("card_reader_id"), is_active=True).first()
            if not reader:
                messages.error(request, "کارت‌خوان فعال پیدا نشد.")
                return redirect("billing:bank")
            reader.is_default = True
            reader.save(update_fields=["is_default", "updated_at"])
            messages.success(request, "کارت‌خوان پیش‌فرض برای این تعمیرگاه تغییر کرد.")
        elif action == "bank_sms_default":
            bank = BankAccount.objects.filter(pk=request.POST.get("bank_id"), is_active=True).first()
            if not bank:
                messages.error(request, "حساب بانکی فعال پیدا نشد.")
                return redirect("billing:bank")
            bank.is_sms_default = True
            try:
                bank.save(update_fields=["is_sms_default"])
            except ValidationError as exc:
                messages.error(request, "حساب برای پیام بدهی انتخاب نشد: " + " ".join(exc.messages))
                return redirect("billing:bank")
            messages.success(request, "حساب پیش‌فرض پیامک بدهی تغییر کرد.")
        elif action == "cashbox":
            title = normalize_digits(request.POST.get("title", "")).strip()
            if not title:
                messages.error(request, "عنوان صندوق نقدی الزامی است.")
                return redirect("billing:cashbox")
            try:
                CashBox.objects.create(
                    title=title,
                    custodian=normalize_digits(request.POST.get("custodian", "")).strip(),
                    opening_balance=normalize_signed_money(request.POST.get("opening_balance")),
                    is_default=request.POST.get("is_default") == "on",
                    is_active=True,
                )
            except (ValidationError, IntegrityError) as exc:
                messages.error(request, "تعریف صندوق انجام نشد: " + " ".join(getattr(exc, "messages", []) or [str(exc)]))
                return redirect("billing:cashbox")
            messages.success(request, "صندوق نقدی ثبت شد.")
        elif action == "cashbox_update":
            cash_box = CashBox.objects.filter(pk=request.POST.get("cash_box_id")).first()
            title = normalize_digits(request.POST.get("title", "")).strip()
            if not cash_box or not title:
                messages.error(request, "صندوق یا عنوان آن معتبر نیست.")
                return redirect("billing:cashbox")
            cash_box.title = title
            cash_box.custodian = normalize_digits(request.POST.get("custodian", "")).strip()
            cash_box.opening_balance = normalize_signed_money(request.POST.get("opening_balance"))
            cash_box.is_default = request.POST.get("is_default") == "on"
            cash_box.is_active = request.POST.get("is_active") == "on"
            try:
                cash_box.save()
            except (ValidationError, IntegrityError) as exc:
                messages.error(request, "ویرایش صندوق انجام نشد: " + " ".join(getattr(exc, "messages", []) or [str(exc)]))
                return redirect("billing:cashbox")
            messages.success(request, "مشخصات صندوق ذخیره شد.")
        elif action == "cash_transfer":
            direction = (request.POST.get("direction") or "bank_to_cash").strip()
            if direction not in {"bank_to_cash", "cash_to_bank"}:
                messages.error(request, "جهت انتقال بانک و صندوق معتبر نیست.")
                return redirect("billing:cashbox")
            amount = normalize_money(request.POST.get("amount"))
            bank = active_financial_bank(request.POST.get("bank") or None)
            cash_box = active_cash_box(request.POST.get("cash_box") or None)
            if amount <= 0 or not bank or not cash_box:
                messages.error(request, "مبلغ، حساب بانکی و صندوق فعال برای انتقال الزامی است.")
                return redirect("billing:cashbox")
            try:
                document_date, transaction_date = accounting_document_date(request.POST.get("document_date", ""))
                FinancialTransaction.objects.create(
                    kind="cash_withdrawal" if direction == "bank_to_cash" else "cash_deposit",
                    amount=amount,
                    method="transfer",
                    bank=bank,
                    cash_box=cash_box,
                    document_date=document_date,
                    transaction_date=transaction_date,
                    document_number=normalize_digits(request.POST.get("document_number", "")).strip()[:80],
                    description=(
                        normalize_digits(request.POST.get("description", "")).strip()
                        or (f"انتقال از بانک {bank.name} به صندوق {cash_box.title}" if direction == "bank_to_cash" else f"واریز از صندوق {cash_box.title} به بانک {bank.name}")
                    ),
                )
            except ValidationError as exc:
                messages.error(request, "انتقال انجام نشد: " + " ".join(exc.messages))
                return redirect("billing:cashbox")
            messages.success(request, "انتقال داخلی بانک و صندوق ثبت شد؛ این رویداد درآمد یا هزینه محسوب نمی‌شود.")
        elif action == "cash_reconcile":
            cash_box = active_cash_box(request.POST.get("cash_box") or None)
            counted = normalize_signed_money(request.POST.get("counted_balance"))
            if not cash_box:
                messages.error(request, "صندوق فعال برای شمارش انتخاب نشده است.")
                return redirect("billing:cashbox")
            try:
                reconciliation = CashBoxReconciliation.objects.create(
                    cash_box=cash_box,
                    counted_balance=counted,
                    adjustment_applied=request.POST.get("apply_adjustment") == "on",
                    document_date=normalize_digits(request.POST.get("document_date", "")).strip(),
                    note=normalize_digits(request.POST.get("note", "")).strip(),
                    created_by=request.user,
                )
            except ValidationError as exc:
                messages.error(request, "ثبت شمارش صندوق انجام نشد: " + " ".join(exc.messages))
                return redirect("billing:cashbox")
            if reconciliation.difference and reconciliation.adjustment_applied:
                messages.warning(request, f"شمارش ثبت شد؛ مغایرت {reconciliation.difference:,.0f} تومان با تأیید شما به مانده فیزیکی صندوق اعمال شد و رکورد ممیزی حفظ شد.")
            elif reconciliation.difference:
                messages.warning(request, f"شمارش ثبت شد؛ مغایرت صندوق {reconciliation.difference:,.0f} تومان است و تا زمان تأیید اصلاح، مانده دفتر تغییر نکرد.")
            else:
                messages.success(request, "شمارش صندوق ثبت شد و با مانده دفتر مغایرت ندارد.")
        elif action in {"party", "party_quick"}:
            AccountParty.objects.create(
                name=request.POST.get("name", "").strip(),
                phone=request.POST.get("phone", "").strip(),
                kind=request.POST.get("kind", "customer"),
                credit_limit=normalize_money(request.POST.get("credit_limit")),
                opening_balance=normalize_signed_money(request.POST.get("opening_balance")),
                note=request.POST.get("note", "").strip(),
            )
            if action == "party_quick":
                target_tab = request.POST.get("next_tab") or active_tab
                if target_tab not in VALID_TABS or target_tab == "overview":
                    target_tab = "receipt"
                return redirect(f"billing:{target_tab}")
        elif action == "expense_category":
            title = request.POST.get("title", "").strip()
            if title:
                recurring = request.POST.get("is_recurring_monthly") == "on"
                amount = normalize_money(request.POST.get("recurring_amount"))
                day = int(only_digits(request.POST.get("recurring_day")) or 1)
                if recurring and amount <= 0:
                    messages.error(request, "برای سرفصل ماهانه، مبلغ دوره‌ای باید بیشتر از صفر باشد.")
                    return redirect("billing:expense")
                ExpenseCategory.objects.get_or_create(title=title, defaults={
                    "is_recurring_monthly": recurring,
                    "recurring_amount": amount,
                    "recurring_day": max(1, min(day, 28)),
                })
                messages.success(request, "سرفصل هزینه ثبت شد.")
        elif action == "expense_category_update":
            category = ExpenseCategory.objects.filter(id=request.POST.get("category_id")).first()
            title = request.POST.get("title", "").strip()
            is_active = request.POST.get("is_active") == "on"
            if not category:
                messages.error(request, "سرفصل هزینه پیدا نشد.")
                return redirect("billing:expense")
            if not title:
                messages.error(request, "عنوان سرفصل هزینه الزامی است.")
                return redirect("billing:expense")
            duplicate = ExpenseCategory.objects.filter(title=title).exclude(id=category.id).exists()
            if duplicate:
                messages.error(request, "سرفصل هزینه با این عنوان از قبل وجود دارد.")
                return redirect("billing:expense")
            category.title = title
            category.is_active = is_active
            category.is_recurring_monthly = request.POST.get("is_recurring_monthly") == "on"
            category.recurring_amount = normalize_money(request.POST.get("recurring_amount"))
            category.recurring_day = max(1, min(int(only_digits(request.POST.get("recurring_day")) or 1), 28))
            if category.is_recurring_monthly and category.recurring_amount <= 0:
                messages.error(request, "برای سرفصل ماهانه، مبلغ دوره‌ای باید بیشتر از صفر باشد.")
                return redirect("billing:expense")
            category.save(update_fields=["title", "is_active", "is_recurring_monthly", "recurring_amount", "recurring_day"])
            messages.success(request, "سرفصل هزینه ویرایش شد.")
        elif action == "expense_category_delete":
            category = ExpenseCategory.objects.filter(id=request.POST.get("category_id")).first()
            if not category:
                messages.error(request, "سرفصل هزینه پیدا نشد.")
                return redirect("billing:expense")
            if FinancialTransaction.objects.filter(expense_category=category).exists():
                category.is_active = False
                category.save(update_fields=["is_active"])
                messages.warning(request, "این سرفصل در اسناد مالی استفاده شده؛ حذف فیزیکی نشد و غیرفعال شد.")
            else:
                category.delete()
                messages.success(request, "سرفصل هزینه حذف شد.")
        elif action == "petty":
            petty_title = normalize_digits(request.POST.get("title", "")).strip()
            if not petty_title:
                messages.error(request, "عنوان تنخواه الزامی است.")
                return redirect("billing:petty")
            PettyCashFund.objects.create(
                title=petty_title,
                custodian=request.POST.get("custodian", "").strip(),
                account_number=only_digits(request.POST.get("account_number", ""))[:80],
                card_number=only_digits(request.POST.get("card_number", ""))[:40],
                opening_balance=normalize_signed_money(request.POST.get("opening_balance")),
            )
        elif action == "petty_update":
            petty = PettyCashFund.objects.filter(pk=request.POST.get("petty_id")).first()
            petty_title = normalize_digits(request.POST.get("title", "")).strip()
            if not petty or not petty_title:
                messages.error(request, "تنخواه یا عنوان آن معتبر نیست.")
                return redirect("billing:petty")
            petty.title = petty_title
            petty.custodian = request.POST.get("custodian", "").strip()
            petty.account_number = only_digits(request.POST.get("account_number", ""))[:80]
            petty.card_number = only_digits(request.POST.get("card_number", ""))[:40]
            petty.is_active = request.POST.get("is_active") == "on"
            petty.save(update_fields=["title", "custodian", "account_number", "card_number", "is_active"])
            messages.success(request, "مشخصات تنخواه ویرایش شد.")
        elif action == "inventory_purchase":
            party_id = request.POST.get("party") or None
            try:
                document_date, transaction_date = accounting_document_date(request.POST.get("document_date", ""))
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect("billing:purchase")
            description = normalize_digits(request.POST.get("description", "")).strip()
            bank_card_id = request.POST.get("bank_card") or None
            bank_transfer_id = request.POST.get("bank_transfer") or None
            bank_gateway_id = request.POST.get("bank_gateway") or None

            if not party_id:
                messages.error(request, "در خرید قطعه، انتخاب فروشنده از لیست الزامی است.")
                return redirect("billing:purchase")

            part_ids = request.POST.getlist("part")
            product_names = request.POST.getlist("product_name")
            quantities = request.POST.getlist("quantity")
            buy_prices = request.POST.getlist("unit_price")
            sale_prices = request.POST.getlist("sale_price")
            selected_colors = request.POST.getlist("color")
            purchase_lines = []
            purchase_total = Decimal("0")
            seen_any_line = False
            for idx, part_id in enumerate(part_ids):
                part_id = (part_id or "").strip()
                if not part_id:
                    continue
                seen_any_line = True
                part = InventoryPart.objects.filter(id=part_id, is_active=True).first()
                qty = normalize_money(quantities[idx] if idx < len(quantities) else "")
                unit_price = normalize_money(buy_prices[idx] if idx < len(buy_prices) else "")
                sale_price = normalize_money(sale_prices[idx] if idx < len(sale_prices) else "")
                product_name = " ".join((product_names[idx] if idx < len(product_names) else "").split())
                selected_color = " ".join((selected_colors[idx] if idx < len(selected_colors) else "").split())[:80]
                if not part:
                    messages.error(request, "یکی از قطعات انتخاب‌شده پیدا نشد یا غیرفعال است.")
                    return redirect("billing:purchase")
                if part.master_item_id:
                    # A central SKU is the source of truth. Do not let a
                    # manually typed line label create a second, ungoverned
                    # product identity in accounting or stock movements.
                    product_name = part.master_item.name
                    if part.master_item.part_quality:
                        product_name = f"{product_name} — {part.master_item.part_quality}"
                if qty <= 0:
                    messages.error(request, f"تعداد خرید برای قطعه «{part.name}» باید بیشتر از صفر باشد.")
                    return redirect("billing:purchase")
                if unit_price <= 0:
                    messages.error(request, f"قیمت خرید برای قطعه «{part.name}» باید بیشتر از صفر باشد.")
                    return redirect("billing:purchase")
                if not product_name:
                    messages.error(request, f"نام محصول خریداری‌شده برای قطعه والد «{part.name}» الزامی است.")
                    return redirect("billing:purchase")
                if part.has_color_variant and not selected_color:
                    messages.error(request, f"قطعه «{part.name}» وابسته به رنگ است؛ رنگ خرید را انتخاب کنید.")
                    return redirect("billing:purchase")
                if not part.has_color_variant:
                    selected_color = ""
                master = part.master_item
                line_amount = qty * unit_price
                purchase_total += line_amount
                purchase_lines.append({
                    "part": part,
                    "qty": qty,
                    "unit_price": unit_price,
                    "sale_price": sale_price,
                    "amount": line_amount,
                    "product_name": product_name[:180],
                    "parent_brand": (part.selected_device_brand or (master.parent_name if master else "") or part.compatible_brands)[:120],
                    "parent_model": (part.selected_device_model or part.compatible_models)[:180],
                    "parent_category": ((master.category if master else "") or part.category_title)[:160],
                    "parent_part": ((master.name if master else "") or part.name)[:180],
                    "color": selected_color,
                    "colors": {selected_color: str(qty)} if selected_color else {},
                })

            if not seen_any_line or not purchase_lines:
                messages.error(request, "برای ثبت خرید حداقل یک قطعه را انتخاب کنید.")
                return redirect("billing:purchase")

            pay_cash = normalize_money(request.POST.get("pay_cash"))
            pay_card = normalize_money(request.POST.get("pay_card"))
            pay_transfer = normalize_money(request.POST.get("pay_transfer"))
            pay_gateway = normalize_money(request.POST.get("pay_gateway"))
            pay_credit = normalize_money(request.POST.get("pay_credit"))
            selected_check_ids = [cid for cid in request.POST.getlist("payment_check_ids") if str(cid).strip()]
            selected_checks = list(Check.objects.filter(id__in=selected_check_ids, status="received").select_related("party"))
            if len(selected_checks) != len(set(selected_check_ids)):
                messages.error(request, "یکی از چک‌های انتخاب‌شده برای پرداخت خرید معتبر نیست یا قبلاً تعیین تکلیف شده است.")
                return redirect("billing:purchase")
            check_total = sum((c.amount for c in selected_checks), Decimal("0"))
            paid_total = pay_cash + pay_card + pay_transfer + pay_gateway + pay_credit + check_total
            if paid_total != purchase_total:
                messages.error(request, f"جمع پرداخت‌ها باید دقیقاً برابر جمع خرید باشد. جمع خرید: {purchase_total:,.0f} تومان، جمع پرداخت: {paid_total:,.0f} تومان.")
                return redirect("billing:purchase")
            purchase_cash_box = None
            if pay_cash > 0:
                purchase_cash_box = active_cash_box(request.POST.get("cash_box") or None)
                if not purchase_cash_box:
                    purchase_cash_box = CashBox.objects.filter(is_active=True, is_default=True).first()
                if not purchase_cash_box:
                    messages.error(request, "برای بخش نقدی خرید، صندوق نقدی فعال الزامی است.")
                    return redirect("billing:purchase")
            for amount_value, bank_field, label in (
                (pay_card, "bank_card", "کارت"),
                (pay_transfer, "bank_transfer", "حواله/کارت‌به‌کارت"),
                (pay_gateway, "bank_gateway", "درگاه/بانکی"),
            ):
                if amount_value <= 0:
                    continue
                bank = active_financial_bank(request.POST.get(bank_field) or None)
                if not bank:
                    messages.error(request, f"برای پرداخت {label}، حساب بانکی فعال و متعلق به همین فضای کاری را انتخاب کنید.")
                    return redirect("billing:purchase")
                if bank_field == "bank_card":
                    bank_card_id = bank.pk
                elif bank_field == "bank_transfer":
                    bank_transfer_id = bank.pk
                else:
                    bank_gateway_id = bank.pk

            party = AccountParty.objects.filter(id=party_id).first()
            if not party:
                messages.error(request, "فروشنده انتخاب‌شده معتبر نیست.")
                return redirect("billing:purchase")
            line_summary = "، ".join([f"{line['qty']} عدد/واحد {line['product_name']}" for line in purchase_lines])
            base_desc = f"خرید قطعه از {party.name}: {line_summary}"
            if description:
                base_desc = f"{base_desc}. {description}"

            with transaction.atomic():
                inventory_invoice = InventoryInvoice.objects.create(
                    document_type="purchase",
                    party=party,
                    document_date=document_date,
                    transaction_date=transaction_date,
                    subtotal=purchase_total,
                    total_amount=purchase_total,
                    description=description,
                    settlement_group=uuid.uuid4(),
                    created_by=request.user,
                )
                for line in purchase_lines:
                    # PostgreSQL cannot apply FOR UPDATE to the nullable side of
                    # the LEFT JOIN created by select_related("master_item").
                    part = InventoryPart.objects.select_for_update().get(pk=line["part"].pk)
                    old_qty = part.quantity or Decimal("0")
                    old_value = old_qty * (part.avg_buy_price or Decimal("0"))
                    part.quantity = old_qty + line["qty"]
                    if part.quantity > 0:
                        part.avg_buy_price = (old_value + line["amount"]) / part.quantity
                    update_fields = ["quantity", "avg_buy_price", "updated_at"]
                    if line["sale_price"] > 0:
                        part.sale_price = line["sale_price"]
                        update_fields.append("sale_price")
                    if line["colors"]:
                        color_stock = dict(part.color_stock or {})
                        for color, color_qty in line["colors"].items():
                            color_stock[color] = str(Decimal(str(color_stock.get(color, 0))) + Decimal(color_qty))
                        part.color_stock = color_stock
                        update_fields.append("color_stock")
                    part.save(update_fields=update_fields)
                    InventoryMovement.objects.create(
                        part=part,
                        kind="in",
                        quantity=line["qty"],
                        unit_price=line["unit_price"],
                        product_name=line["product_name"],
                        parent_brand=line["parent_brand"],
                        parent_model=line["parent_model"],
                        parent_category=line["parent_category"],
                        parent_part=line["parent_part"],
                        note=f"خرید از بخش مالی - {party.name}",
                        inventory_invoice=inventory_invoice,
                        stock_before=old_qty,
                        stock_after=part.quantity,
                        created_by=request.user,
                        reference=inventory_invoice.number,
                        color=line["color"],
                    )
                    material_details = " | ".join(
                        value for value in [
                            line["parent_brand"], line["parent_model"],
                            line["parent_category"], line["parent_part"],
                        ] if value
                    )
                    InventoryInvoiceLine.objects.create(
                        invoice=inventory_invoice,
                        part=part,
                        description=line["product_name"],
                        material_details=material_details,
                        delivery_date=document_date,
                        quantity=line["qty"],
                        unit_price=line["unit_price"],
                        line_total=line["amount"],
                        color_breakdown=line["colors"],
                    )

                payment_parts = [
                    ("cash", pay_cash, None, "نقدی"),
                    ("card", pay_card, bank_card_id, "کارت"),
                    ("transfer", pay_transfer, bank_transfer_id, "حواله/کارت‌به‌کارت"),
                    ("gateway", pay_gateway, bank_gateway_id, "درگاه/بانکی"),
                    ("credit", pay_credit, None, "نسیه"),
                ]
                for method, amount, bank_id, label in payment_parts:
                    if amount <= 0:
                        continue
                    FinancialTransaction.objects.create(
                        kind="purchase",
                        amount=amount,
                        method=method,
                        party_id=party_id,
                        bank_id=bank_id,
                        cash_box_id=purchase_cash_box.pk if method == "cash" and purchase_cash_box else None,
                        inventory_invoice=inventory_invoice,
                        description=f"{base_desc} - پرداخت {label}",
                        document_date=document_date,
                        transaction_date=transaction_date,
                        document_number=inventory_invoice.number,
                        settlement_group=inventory_invoice.settlement_group,
                    )

                if selected_checks:
                    try:
                        for selected_check in selected_checks:
                            spend_received_check_for_purchase_service(
                                check_id=selected_check.pk,
                                spent_to_id=party_id,
                                spent_date=document_date,
                                spent_note=f"پرداخت خرید قطعه به {party.name}",
                                inventory_invoice=inventory_invoice,
                                description=f"{base_desc} - پرداخت با چک دریافتی شماره {selected_check.number}",
                                document_number=inventory_invoice.number,
                                settlement_group=inventory_invoice.settlement_group,
                            )
                    except (ValidationError, IntegrityError) as exc:
                        transaction.set_rollback(True)
                        messages.error(request, "ثبت خرید انجام نشد؛ وضعیت چک هم‌زمان تغییر کرده است. همه تغییرات این خرید برگشت خورد. " + " ".join(getattr(exc, "messages", []) or [str(exc)]))
                        return redirect("billing:purchase")
            messages.success(request, f"فاکتور خرید {inventory_invoice.number} ایجاد شد، موجودی انبار به‌روزرسانی شد و پرداخت ترکیبی ثبت شد.")
            return redirect("billing:inventory_invoice", invoice_id=inventory_invoice.id)
        elif action == "inventory_sale":
            part = InventoryPart.objects.filter(id=request.POST.get("part"), is_active=True).first()
            qty = normalize_money(request.POST.get("quantity"))
            unit_price = normalize_money(request.POST.get("unit_price"))
            party_id = request.POST.get("party") or None
            bank_id = request.POST.get("bank") or None
            try:
                document_date, transaction_date = accounting_document_date(request.POST.get("document_date", ""))
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect("billing:sale")
            description = normalize_digits(request.POST.get("description", "")).strip()
            sale_color = normalize_digits(request.POST.get("sale_color", "")).strip()[:80]
            if not part:
                messages.error(request, "قطعه انتخاب‌شده پیدا نشد.")
                return redirect("billing:sale")
            if qty <= 0 or unit_price <= 0:
                messages.error(request, "تعداد و قیمت فروش باید بیشتر از صفر باشد.")
                return redirect("billing:sale")
            current_qty = part.quantity or Decimal("0")
            if qty > current_qty:
                messages.error(request, f"موجودی {part.name} کافی نیست. موجودی فعلی: {current_qty}")
                return redirect("billing:sale")
            amount = qty * unit_price
            party = AccountParty.objects.filter(id=party_id).first() if party_id else None
            method = request.POST.get("method", "card")
            if method not in {"cash", "card", "transfer", "gateway", "credit"}:
                messages.error(request, "روش تسویه فروش معتبر نیست.")
                return redirect("billing:sale")
            if method == "credit" and not party:
                messages.error(request, "برای فروش نسیه، انتخاب طرف حساب الزامی است.")
                return redirect("billing:sale")
            bank = active_financial_bank(bank_id) if bank_id else None
            if method in {"card", "transfer", "gateway"} and not bank:
                messages.error(request, "برای دریافت غیرنقدی، حساب بانکی فعال و متعلق به همین فضای کاری را انتخاب کنید.")
                return redirect("billing:sale")
            if method in {"cash", "credit"} and bank_id:
                messages.error(request, "برای فروش نقدی یا نسیه نباید حساب بانکی انتخاب شود.")
                return redirect("billing:sale")
            sale_cash_box = None
            if method == "cash":
                sale_cash_box = active_cash_box(request.POST.get("cash_box") or None) or CashBox.objects.filter(is_active=True, is_default=True).first()
                if not sale_cash_box:
                    messages.error(request, "برای فروش نقدی، صندوق مقصد الزامی است.")
                    return redirect("billing:sale")
            bank_id = bank.pk if bank else None
            with transaction.atomic():
                locked_part = InventoryPart.objects.select_for_update().get(pk=part.pk)
                if qty > (locked_part.quantity or Decimal("0")):
                    messages.error(request, f"موجودی {locked_part.name} در همین لحظه کافی نیست.")
                    return redirect("billing:sale")
                color_stock = dict(locked_part.color_stock or {})
                if color_stock:
                    if not sale_color or sale_color not in color_stock:
                        messages.error(request, "برای کالای رنگ‌دار، رنگ موجود را انتخاب کنید.")
                        return redirect("billing:sale")
                    color_quantity = Decimal(str(color_stock.get(sale_color, 0)))
                    if qty > color_quantity:
                        messages.error(request, f"موجودی رنگ {sale_color} کافی نیست؛ موجودی این رنگ {color_quantity} است.")
                        return redirect("billing:sale")
                inventory_invoice = InventoryInvoice.objects.create(
                    document_type="sale",
                    party=party,
                    document_date=document_date,
                    transaction_date=transaction_date,
                    subtotal=amount,
                    total_amount=amount,
                    description=description,
                    settlement_group=uuid.uuid4(),
                    created_by=request.user,
                )
                locked_part.quantity = (locked_part.quantity or Decimal("0")) - qty
                update_fields = ["quantity", "updated_at"]
                if color_stock:
                    color_stock[sale_color] = str(Decimal(str(color_stock[sale_color])) - qty)
                    locked_part.color_stock = color_stock
                    update_fields.append("color_stock")
                locked_part.save(update_fields=update_fields)
                InventoryMovement.objects.create(
                    part=locked_part,
                    kind="out",
                    quantity=qty,
                    unit_price=unit_price,
                    note=description or "فروش قطعه از بخش مالی",
                    inventory_invoice=inventory_invoice,
                    stock_before=(locked_part.quantity or Decimal("0")) + qty,
                    stock_after=locked_part.quantity,
                    created_by=request.user,
                    reference=inventory_invoice.number,
                    color=sale_color,
                )
                material_details = " | ".join(
                    value for value in [
                        locked_part.selected_device_brand or locked_part.compatible_brands,
                        locked_part.selected_device_model or locked_part.compatible_models,
                        locked_part.category_title,
                    ] if value
                )
                InventoryInvoiceLine.objects.create(
                    invoice=inventory_invoice,
                    part=locked_part,
                    description=locked_part.name,
                    material_details=material_details,
                    delivery_date=document_date,
                    quantity=qty,
                    unit_price=unit_price,
                    line_total=amount,
                    color_breakdown={sale_color: str(qty)} if sale_color else {},
                )
                FinancialTransaction.objects.create(
                    kind="sale",
                    amount=amount,
                    method=method,
                    party=party,
                    bank_id=bank_id,
                    cash_box=sale_cash_box,
                    inventory_invoice=inventory_invoice,
                    description=f"فروش {qty} عدد/واحد {locked_part.name}. {description}".strip(),
                    document_date=document_date,
                    transaction_date=transaction_date,
                    document_number=inventory_invoice.number,
                    settlement_group=inventory_invoice.settlement_group,
                )
            messages.success(request, f"فاکتور فروش {inventory_invoice.number} ایجاد شد و موجودی انبار کاهش یافت.")
            return redirect("billing:inventory_invoice", invoice_id=inventory_invoice.id)
        elif action in {"receipt", "payment", "expense", "petty_in", "petty_out"}:
            method = request.POST.get("method", "cash")
            allowed_methods = {
                "receipt": {"cash", "card", "transfer", "gateway"},
                "payment": {"cash", "card", "transfer"},
                "expense": {"cash", "card", "transfer"},
                "petty_in": {"cash", "transfer"},
                "petty_out": {"cash"},
            }[action]
            if method not in allowed_methods:
                messages.error(request, "روش پرداخت/دریافت برای این نوع سند معتبر نیست.")
                return redirect(f"billing:{'receipt' if action == 'receipt' else 'payment' if action == 'payment' else active_tab}")
            amount = normalize_money(request.POST.get("amount"))
            party_id = request.POST.get("party") or None
            bank_id = request.POST.get("bank") or None
            if amount <= 0:
                messages.error(request, "مبلغ سند باید بیشتر از صفر باشد.")
                return redirect(f"billing:{'receipt' if action == 'receipt' else 'payment' if action == 'payment' else active_tab}")
            if action in {"receipt", "payment"} and not party_id:
                messages.error(request, "برای ثبت دریافت یا پرداخت، انتخاب طرف حساب الزامی است.")
                return redirect(f"billing:{action}")
            petty_cash_id = None
            if action in {"petty_in", "petty_out"}:
                petty_cash_id = request.POST.get("petty_cash") or None
                if not petty_cash_id or not PettyCashFund.objects.filter(pk=petty_cash_id, is_active=True).exists():
                    messages.error(request, "برای گردش تنخواه، صندوق تنخواه فعال را انتخاب کنید.")
                    return redirect("billing:petty")
            card_reader = None
            if action == "receipt" and method == "card":
                card_reader = CardReader.objects.filter(id=request.POST.get("card_reader"), is_active=True, bank__is_active=True).select_related("bank").first()
                if not card_reader:
                    messages.error(request, "برای دریافت کارت‌خوان، دستگاه کارت‌خوان فعال را انتخاب کنید.")
                    return redirect("billing:receipt")
                bank_id = card_reader.bank_id
            bank = active_financial_bank(bank_id) if bank_id else None
            if action == "petty_in":
                if not bank:
                    messages.error(request, "برای شارژ تنخواه، حساب بانکی مبدأ الزامی است.")
                    return redirect("billing:petty")
                method = "transfer"
            elif action == "petty_out":
                bank = None
                bank_id = None
                method = "cash"
            elif method in {"card", "transfer", "gateway"} and not bank:
                messages.error(request, "برای روش انتخاب‌شده، حساب بانکی فعال و متعلق به همین فضای کاری الزامی است.")
                return redirect(f"billing:{'receipt' if action == 'receipt' else 'payment' if action == 'payment' else 'expense'}")
            elif method == "cash" and bank_id:
                messages.error(request, "در روش نقدی نباید حساب بانکی انتخاب شود.")
                return redirect(f"billing:{'receipt' if action == 'receipt' else 'payment' if action == 'payment' else 'expense'}")
            cash_box_id = None
            if method == "cash" and action in {"receipt", "payment", "expense"}:
                cash_box = active_cash_box(request.POST.get("cash_box") or None) or CashBox.objects.filter(is_active=True, is_default=True).first()
                if not cash_box:
                    messages.error(request, "برای ثبت گردش نقدی، صندوق فیزیکی فعال را انتخاب کنید.")
                    return redirect(f"billing:{'receipt' if action == 'receipt' else 'payment' if action == 'payment' else 'expense'}")
                cash_box_id = cash_box.pk
            bank_id = bank.pk if bank else None
            try:
                document_date, transaction_date = accounting_document_date(request.POST.get("document_date", ""))
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect(f"billing:{'receipt' if action == 'receipt' else 'payment' if action == 'payment' else active_tab}")
            document_number = normalize_digits(request.POST.get("document_number", "")).strip()[:80]
            description = normalize_digits(request.POST.get("description", "")).strip()
            party_before = None
            balance_before = Decimal("0")
            if action == "receipt" and party_id:
                from repairs.debt_reminders import _party_balance
                party_before = AccountParty.objects.filter(pk=party_id).first()
                balance_before = _party_balance(party_before) if party_before else Decimal("0")
            # Receipt allocation and ledger posting are one atomic event. Each
            # allocated portion is linked to its invoice, so the invoice delta is
            # the only party-balance effect. Only a real overpayment remains as
            # an independent party credit.
            allocated = Decimal("0")
            try:
                with transaction.atomic():
                    settlement_group = uuid.uuid4()
                    if action == "receipt":
                        allocations = allocate_receipt_to_customer_invoices(party_id, amount)
                        allocated = sum((portion for _invoice, portion in allocations), Decimal("0"))
                        common = {
                            "kind": "receipt", "method": method, "party_id": party_id,
                            "bank_id": bank_id, "cash_box_id": cash_box_id, "card_reader": card_reader,
                            "description": description, "document_number": document_number,
                            "document_date": document_date, "transaction_date": transaction_date, "settlement_group": settlement_group,
                        }
                        for invoice, portion in allocations:
                            FinancialTransaction.objects.create(
                                amount=portion, invoice=invoice, **common
                            )
                        remainder = amount - allocated
                        if remainder > 0:
                            FinancialTransaction.objects.create(amount=remainder, **common)
                    else:
                        FinancialTransaction.objects.create(
                            kind=action,
                            amount=amount,
                            method=method,
                            party_id=party_id,
                            bank_id=bank_id,
                            cash_box_id=cash_box_id,
                            card_reader=card_reader,
                            petty_cash_id=petty_cash_id,
                            expense_category_id=request.POST.get("expense_category") or None,
                            description=description,
                            document_number=document_number,
                            document_date=document_date,
                            transaction_date=transaction_date,
                            settlement_group=settlement_group,
                        )
            except ValidationError as exc:
                # Keep cash-balance guards intact while returning a form error.
                messages.error(request, "??? ??? ????? ???: " + " ".join(exc.messages))
                return redirect("billing:receipt" if action == "receipt" else "billing:payment" if action == "payment" else "billing:expense" if action == "expense" else "billing:petty")
            if allocated > 0:
                messages.success(
                    request,
                    f"دریافت ثبت شد و {allocated:,.0f} تومان به فاکتورهای باز تخصیص یافت.",
                )
            if action == "receipt" and party_before and balance_before > 0:
                from repairs.debt_reminders import _party_balance, send_party_settlement_thanks
                party_before.refresh_from_db()
                if _party_balance(party_before) <= 0:
                    send_party_settlement_thanks(party_before)
        elif action == "checkbook":
            bank_id = request.POST.get("bank") or None
            title = normalize_digits(request.POST.get("title", "")).strip()
            if not bank_id:
                messages.error(request, "برای تعریف دسته چک، انتخاب حساب بانکی الزامی است.")
                return redirect("billing:check")
            if not title:
                messages.error(request, "عنوان دسته چک الزامی است.")
                return redirect("billing:check")
            bank = active_financial_bank(bank_id)
            if not bank:
                messages.error(request, "حساب بانکی دسته‌چک باید فعال و متعلق به همین فضای کاری باشد.")
                return redirect("billing:check")
            start_number = only_digits(request.POST.get("start_number", ""))
            end_number = only_digits(request.POST.get("end_number", ""))
            CheckBook.objects.create(
                bank=bank,
                title=title,
                series=normalize_digits(request.POST.get("series", "")).strip(),
                start_number=start_number,
                end_number=end_number,
                next_number=only_digits(request.POST.get("next_number", "")) or start_number,
                note=normalize_digits(request.POST.get("note", "")).strip(),
            )
            messages.success(request, "دسته چک ثبت شد و در صدور چک قابل انتخاب است.")
        elif action == "receive_check":
            party_id = request.POST.get("party") or None
            owner_national_id = only_digits(request.POST.get("owner_national_id", ""))
            bank_name = normalize_digits(request.POST.get("bank_name", "")).strip()
            number = only_digits(request.POST.get("number", "")) or normalize_digits(request.POST.get("number", "")).strip()
            amount = normalize_money(request.POST.get("amount"))
            received_date = normalize_digits(request.POST.get("received_date", "")).strip() or format_jalali_date(timezone.localtime(timezone.now()))
            due_date = normalize_digits(request.POST.get("due_date", "")).strip()
            description = normalize_digits(request.POST.get("description", "")).strip()
            if not party_id:
                messages.error(request, "در دریافت چک، انتخاب شخص از لیست افراد الزامی است.")
                return redirect("billing:check")
            if len(owner_national_id) != 10:
                messages.error(request, "کد ملی صاحب چک باید دقیقاً ۱۰ رقم باشد.")
                return redirect("billing:check")
            if not number or amount <= 0 or not bank_name or not due_date or not description:
                messages.error(request, "شماره، مبلغ، بانک، سررسید و شرح چک باید کامل و معتبر باشند.")
                return redirect("billing:check")
            recipient_national_id = "0000000000"
            try:
                nid = only_digits(WorkshopProfile.current().national_id)
                if len(nid) == 10:
                    recipient_national_id = nid
            except Exception:
                pass
            try:
                receive_check_service(
                    party_id=party_id,
                    number=number,
                    owner_national_id=owner_national_id,
                    bank_name=bank_name,
                    amount=amount,
                    received_date=received_date,
                    due_date=due_date,
                    recipient_national_id=recipient_national_id,
                    description=description,
                )
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect("billing:check")
            messages.success(request, "چک دریافتی ثبت شد؛ بدهی طرف حساب تسویه شد و هنوز هیچ مبلغی وارد بانک نشده است.")
        elif action == "issue_check":
            checkbook_id = request.POST.get("checkbook") or None
            party_id = request.POST.get("party") or None
            recipient_national_id = only_digits(request.POST.get("recipient_national_id", ""))
            issued_date = normalize_digits(request.POST.get("issued_date", "")).strip() or format_jalali_date(timezone.localtime(timezone.now()))
            due_date = normalize_digits(request.POST.get("due_date", "")).strip()
            issued_reason = normalize_digits(request.POST.get("issued_reason", "")).strip()
            amount = normalize_money(request.POST.get("amount"))
            manual_number = only_digits(request.POST.get("number", ""))
            if not checkbook_id or not party_id:
                messages.error(request, "برای صدور چک، دسته‌چک و گیرنده الزامی است.")
                return redirect("billing:check")
            if len(recipient_national_id) != 10:
                messages.error(request, "کد ملی گیرنده چک باید دقیقاً ۱۰ رقم باشد.")
                return redirect("billing:check")
            if amount <= 0 or not due_date or not issued_reason:
                messages.error(request, "مبلغ، سررسید و شرح صدور چک باید کامل و معتبر باشند.")
                return redirect("billing:check")
            try:
                issue_check_service(
                    checkbook_id=checkbook_id,
                    party_id=party_id,
                    manual_number=manual_number,
                    recipient_national_id=recipient_national_id,
                    amount=amount,
                    issued_date=issued_date,
                    due_date=due_date,
                    issued_reason=issued_reason,
                )
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect("billing:check")
            messages.success(request, "چک صادره ثبت شد؛ طرف حساب تسویه شده ولی خروج بانک فقط هنگام پاس شدن چک ثبت می‌شود.")
        elif action == "spend_check":
            check_id = request.POST.get("check_id")
            spent_to_id = request.POST.get("spent_to") or None
            spent_note = normalize_digits(request.POST.get("spent_note", "")).strip()
            spent_date = normalize_digits(request.POST.get("spent_date", "")).strip() or format_jalali_date(timezone.localtime(timezone.now()))
            if not spent_to_id or not spent_note:
                messages.error(request, "برای واگذاری چک، دریافت‌کننده و شرح واگذاری الزامی است.")
                return redirect("billing:check")
            try:
                spend_received_check_service(
                    check_id=check_id,
                    spent_to_id=spent_to_id,
                    spent_date=spent_date,
                    spent_note=spent_note,
                )
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect("billing:check")
            messages.success(request, "چک دریافتی واگذار شد؛ بدهی به دریافت‌کننده کاهش یافت و حساب بانکی تعمیرگاه تغییری نکرد.")
        elif action == "mark_check_cashed":
            cleared_date = normalize_digits(request.POST.get("cleared_date", "")).strip() or format_jalali_date(timezone.localtime(timezone.now()))
            try:
                result = clear_check_service(
                    check_id=request.POST.get("check_id"),
                    cleared_date=cleared_date,
                    deposit_bank_id=request.POST.get("bank") or None,
                )
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect("billing:check")
            if result.accounting_entries:
                messages.success(request, "چک تعیین تکلیف شد و گردش بانکی متناظر به‌صورت خودکار ثبت شد.")
            else:
                messages.success(request, "چک واگذارشده پاس شد؛ این رویداد گردش بانکی برای تعمیرگاه ایجاد نمی‌کند.")
        elif action == "bounce_check":
            returned_date = normalize_digits(request.POST.get("returned_date", "")).strip() or format_jalali_date(timezone.localtime(timezone.now()))
            reason = normalize_digits(request.POST.get("return_reason", "")).strip()
            if not reason:
                messages.error(request, "برای ثبت برگشتی، علت برگشت چک الزامی است.")
                return redirect("billing:check")
            try:
                result = bounce_check_service(
                    check_id=request.POST.get("check_id"),
                    returned_date=returned_date,
                    reason=reason,
                )
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect("billing:check")
            check = result.check
            if request.POST.get("send_sms", "on") == "on":
                check.owner_sms_body = build_check_bounce_sms(check)
                check.owner_sms_sent_at = timezone.now()
                check.save(update_fields=["owner_sms_body", "owner_sms_sent_at"])
            phone = get_check_owner_phone(check)
            if check.bounce_counterparty_transaction_id and check.debt_transaction_id:
                accounting_note = "بدهی صاحب چک و بدهی به دریافت‌کننده واگذاری هر دو به وضعیت قبل برگشتند."
            elif check.bounce_counterparty_transaction_id:
                accounting_note = "بدهی به گیرنده چک صادره به حساب او بازگردانده شد."
            else:
                accounting_note = "بدهی صاحب چک دوباره به حساب او برگشت."
            if phone:
                messages.warning(request, f"چک برگشتی ثبت شد. {accounting_note} پیام پیگیری برای {phone} آماده شد.")
            else:
                messages.warning(request, f"چک برگشتی ثبت شد. {accounting_note}")
        elif action == "return_check_to_owner":
            returned_to_owner_date = normalize_digits(request.POST.get("returned_to_owner_date", "")).strip() or format_jalali_date(timezone.localtime(timezone.now()))
            note = normalize_digits(request.POST.get("returned_to_owner_note", "")).strip()
            if not note:
                messages.error(request, "برای تحویل فیزیکی چک برگشتی، توضیح یا رسید تحویل الزامی است.")
                return redirect("billing:check")
            try:
                return_bounced_check_to_owner_service(
                    check_id=request.POST.get("check_id"),
                    returned_to_owner_date=returned_to_owner_date,
                    note=note,
                )
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect("billing:check")
            messages.success(request, "تحویل فیزیکی چک برگشتی ثبت شد؛ اسناد مالی برگشت برای حفظ سابقه حذف نمی‌شوند.")
        return redirect_to_tab(action or active_tab, active_tab)

    selected_period, date_from, date_to = financial_date_range(request, active_tab)
    organization = getattr(request, "organization", None)
    financial_backup_settings = dict(getattr(organization, "metadata", {}) or {}) if organization else {}
    invoices = Invoice.objects.select_related("repair", "repair__device", "repair__device__customer").order_by("-id")
    paid = invoices.filter(is_paid=True)
    unpaid = invoices.filter(is_paid=False)
    period_invoices = invoices.filter(repair__created_at__date__gte=date_from, repair__created_at__date__lte=date_to)
    money_field = DecimalField(max_digits=20, decimal_places=2)
    zero_money = Value(Decimal("0"), output_field=money_field)
    invoice_metrics = period_invoices.aggregate(
        revenue=Coalesce(Sum(F("total_cost") - F("discount_amount")), zero_money),
        cash_in=Coalesce(Sum(F("paid_amount") + F("deposit_amount")), zero_money),
        invoice_count=Count("id"),
        paid_count=Count("id", filter=Q(is_paid=True)),
        unpaid_count=Count("id", filter=Q(is_paid=False)),
    )
    revenue = invoice_metrics["revenue"]
    cash_in = invoice_metrics["cash_in"]
    outstanding_expression = Greatest(
        F("total_cost") - F("discount_amount") - F("deposit_amount") - F("paid_amount"),
        zero_money,
        output_field=money_field,
    )
    receivable = unpaid.aggregate(
        total=Coalesce(Sum(outstanding_expression), zero_money)
    )["total"]
    largest_invoice_rows = list(
        unpaid.annotate(outstanding=outstanding_expression)
        .filter(outstanding__gt=0)
        .order_by("-outstanding", "-id")[:6]
    )
    unpaid_invoice_rows = [
        {
            "invoice": invoice,
            "customer": invoice.repair.device.customer.name,
            "outstanding": invoice.outstanding,
        }
        for invoice in largest_invoice_rows
    ]
    issue_costs = RepairIssueCost.objects.filter(
        repair__created_at__date__gte=date_from,
        repair__created_at__date__lte=date_to,
    )
    issue_metrics = issue_costs.aggregate(
        **{
            field: Coalesce(Sum(field), zero_money)
            for field in ("part_buy_price", "part_profit", "technician_fee", "shop_profit", "extra_cost")
        }
    )
    part_buy = issue_metrics["part_buy_price"]
    part_profit = issue_metrics["part_profit"]
    technician_fee = issue_metrics["technician_fee"]
    shop_profit = issue_metrics["shop_profit"]
    extra_cost = issue_metrics["extra_cost"]
    direct_costs = part_buy + technician_fee + extra_cost
    gross_profit = revenue - direct_costs
    operating_cost = technician_fee + extra_cost

    transactions = FinancialTransaction.objects.filter(
        transaction_date__gte=date_from,
        transaction_date__lte=date_to,
    ).select_related("party", "bank", "card_reader", "card_reader__bank", "petty_cash", "cash_box", "expense_category", "invoice").order_by("-transaction_date", "-id")
    transaction_page = None
    transaction_tab_kinds = {
        "receipt": ["receipt"],
        "payment": ["payment"],
        "expense": ["expense"],
        "petty": ["petty_in", "petty_out"],
        "cashbox": ["cash_withdrawal", "cash_deposit"],
    }
    if active_tab in transaction_tab_kinds:
        transaction_page = Paginator(
            transactions.filter(kind__in=transaction_tab_kinds[active_tab]), 50
        ).get_page(request.GET.get("page"))
    summary = period_summary(date_from, date_to, organization_id=getattr(organization, "pk", None))
    receipts = summary["receipt_total"]
    payments = summary["payment_total"]
    purchase_total = summary["purchase_total"]
    sale_total = summary["sale_total"]
    sale_return_total = summary["sale_return_total"]
    expense_transactions_total = summary["expense_total"]
    petty_out_total = summary["petty_out_total"]
    expenses = expense_transactions_total + petty_out_total + sale_return_total
    operating_expenses = expenses
    net_profit = gross_profit - operating_expenses
    petty_in_total = summary["petty_in_total"]

    banks_qs = BankAccount.objects.filter(is_active=True).select_related("bank_ref").order_by("name")
    card_readers_qs = CardReader.objects.filter(is_active=True).select_related("bank").order_by("-is_default", "name")
    iranian_banks_qs = IranianBank.objects.filter(is_active=True).order_by("name")
    # Receipt/payment forms must contain every financial party. Limiting this
    # queryset to the last 500 rows made older migrated customers impossible to
    # select (their ledger still existed, but the UI silently hid them).
    parties_qs = AccountParty.objects.only("id", "name", "phone", "kind").order_by("name", "id")
    party_q = normalize_digits(request.GET.get("party_q", "")).strip()
    party_kind = (request.GET.get("party_kind") or "").strip()
    party_list_qs = AccountParty.objects.order_by("name", "id")
    if party_q:
        party_list_qs = party_list_qs.filter(
            Q(name__icontains=party_q) | Q(phone__icontains=only_digits(party_q)) | Q(note__icontains=party_q)
        )
    if party_kind in dict(AccountParty.KIND):
        party_list_qs = party_list_qs.filter(kind=party_kind)
    party_page = Paginator(party_list_qs, 15).get_page(request.GET.get("party_page") or 1)
    expense_categories_qs = ExpenseCategory.objects.filter(is_active=True).order_by("title")
    petty_funds_qs = PettyCashFund.objects.filter(is_active=True).order_by("title")
    cash_boxes_qs = CashBox.objects.filter(is_active=True).order_by("-is_default", "title")
    checkbooks_qs = CheckBook.objects.filter(is_active=True).select_related("bank").order_by("bank__name", "title")

    petty_balance = Decimal("0")
    cash_balance = Decimal("0")
    bank_balance = Decimal("0")

    check_filters = {
        "q": normalize_digits(request.GET.get("q", "")).strip(),
        "number": normalize_digits(request.GET.get("check_number", "")).strip(),
        "account": normalize_digits(request.GET.get("account_number", "")).strip(),
        "owner": request.GET.get("owner", "").strip(),
        "national_id": only_digits(request.GET.get("national_id", "")),
        "recipient_national_id": only_digits(request.GET.get("recipient_national_id", "")),
        "status": request.GET.get("check_status", "").strip(),
        "sort": request.GET.get("check_sort", "due_asc").strip(),
    }
    check_search_performed = any(value for key, value in check_filters.items() if key != "sort")
    checks = Check.objects.select_related("party", "bank", "spent_to").order_by("due_date", "-created_at")
    if check_filters["q"]:
        q = check_filters["q"]
        checks = checks.filter(
            Q(number__icontains=q) | Q(owner_name__icontains=q) | Q(owner_national_id__icontains=only_digits(q)) | Q(bank_name__icontains=q) | Q(recipient_national_id__icontains=only_digits(q)) |
            Q(party__name__icontains=q) | Q(party__phone__icontains=only_digits(q)) |
            Q(spent_to__name__icontains=q) | Q(description__icontains=q) | Q(issued_reason__icontains=q) | Q(issued_to_name__icontains=q) | Q(spent_note__icontains=q) | Q(bank__name__icontains=q) | Q(checkbook__title__icontains=q) |
            Q(bank__account_number__icontains=only_digits(q)) | Q(bank__card_number__icontains=only_digits(q))
        )
    if check_filters["number"]:
        checks = checks.filter(number__icontains=check_filters["number"])
    if check_filters["account"]:
        acc = check_filters["account"]
        checks = checks.filter(Q(bank__account_number__icontains=acc) | Q(bank__card_number__icontains=acc))
    if check_filters["owner"]:
        owner = check_filters["owner"]
        checks = checks.filter(Q(owner_name__icontains=owner) | Q(party__name__icontains=owner) | Q(spent_to__name__icontains=owner))
    if check_filters["national_id"]:
        nid = check_filters["national_id"]
        checks = checks.filter(Q(recipient_national_id__icontains=nid) | Q(owner_national_id__icontains=nid) | Q(party__note__icontains=nid))
    if check_filters["recipient_national_id"]:
        checks = checks.filter(recipient_national_id__icontains=check_filters["recipient_national_id"])
    if check_filters["status"]:
        checks = checks.filter(status=check_filters["status"])
    if check_filters.get("sort") == "due_desc":
        checks = checks.order_by("-due_date", "-created_at")
    elif check_filters.get("sort") == "amount_desc":
        checks = checks.order_by("-amount", "due_date")
    elif check_filters.get("sort") == "amount_asc":
        checks = checks.order_by("amount", "due_date")
    else:
        checks = checks.order_by("due_date", "-created_at")
    if not check_search_performed:
        checks = checks.filter(status__in=["received", "issued", "spent", "returned"])
    check_page = Paginator(checks, 50).get_page(request.GET.get("page")) if active_tab == "check" else None
    check_rows = annotate_check_discount_values(
        check_page.object_list if check_page else [],
        financial_backup_settings.get("check_discount_monthly_rate", 2),
    )

    bank_rows = []
    bank_period_totals = {}
    for row in transactions.filter(bank__isnull=False).values("bank_id", "kind").annotate(total=Sum("amount")):
        bucket = bank_period_totals.setdefault(row["bank_id"], {"in": Decimal("0"), "out": Decimal("0")})
        if row["kind"] in {"receipt", "sale", "cash_deposit"}:
            bucket["in"] += row["total"] or Decimal("0")
        elif row["kind"] in {"payment", "purchase", "expense", "petty_in", "petty_out", "sale_return", "cash_withdrawal"}:
            bucket["out"] += row["total"] or Decimal("0")
    for bank in banks_qs:
        balance = bank.current_balance if bank.balance_is_initialized else ledger_bank_balance(bank)
        bucket = bank_period_totals.get(bank.pk, {"in": Decimal("0"), "out": Decimal("0")})
        bank_in, bank_out = bucket["in"], bucket["out"]
        bank_balance += balance
        bank_rows.append(
            {
                "bank": bank,
                "in_total": bank_in,
                "out_total": bank_out,
                "balance": balance,
            }
        )

    check_status_metrics = {
        row["status"]: {"count": row["count"], "total": row["total"] or Decimal("0")}
        for row in Check.objects.values("status").annotate(
            count=Count("id"),
            total=Coalesce(Sum("amount"), zero_money),
        )
    }
    check_metric = lambda status: check_status_metrics.get(status, {"count": 0, "total": Decimal("0")})
    received_checks_qs = Check.objects.filter(status="received").select_related("party", "bank")
    issued_checks_qs = Check.objects.filter(status="issued").select_related("party", "bank", "checkbook")
    spent_checks_qs = Check.objects.filter(status="spent").select_related("party", "bank", "spent_to")
    returned_checks_qs = Check.objects.filter(status="returned").select_related("party", "bank")
    cashed_checks_qs = Check.objects.filter(status="cashed").select_related("party", "bank")
    # Form pickers are bounded. Full status totals remain exact DB aggregates,
    # while the searchable check tab is independently paginated above.
    open_received_checks = annotate_check_discount_values(
        received_checks_qs.order_by("due_date_gregorian", "id")[:200],
        financial_backup_settings.get("check_discount_monthly_rate", 2),
    )
    issued_checks = list(issued_checks_qs.order_by("due_date_gregorian", "id")[:200])
    spent_checks = list(spent_checks_qs.order_by("-created_at", "-id")[:200])
    returned_checks = list(returned_checks_qs.order_by("due_date_gregorian", "-id")[:200])
    cashed_checks = list(cashed_checks_qs.order_by("-created_at", "-id")[:200])

    received_checks_total = check_metric("received")["total"]
    issued_checks_total = check_metric("issued")["total"]
    spent_checks_total = check_metric("spent")["total"]
    returned_checks_total = check_metric("returned")["total"]
    cashed_checks_total = check_metric("cashed")["total"]
    received_checks_count = check_metric("received")["count"]
    issued_checks_count = check_metric("issued")["count"]
    spent_checks_count = check_metric("spent")["count"]
    returned_checks_count = check_metric("returned")["count"]
    cashed_checks_count = check_metric("cashed")["count"]
    party_debt_total = summary["party_debt_total"]
    realized_money_filter = Q(method__in=["cash", "card", "transfer", "gateway"]) | Q(method="check", bank__isnull=False)
    realized_metrics = transactions.filter(realized_money_filter).aggregate(
        incoming=Coalesce(Sum("amount", filter=Q(kind__in=["receipt", "sale"])), zero_money),
        outgoing=Coalesce(Sum("amount", filter=Q(kind__in=["payment", "purchase", "expense", "petty_out", "sale_return"])), zero_money),
    )
    realized_cash_in = realized_metrics["incoming"]
    realized_cash_out = realized_metrics["outgoing"]
    net_cash_flow = realized_cash_in - realized_cash_out
    total_liquidity = bank_balance + petty_balance + cash_balance
    collection_rate = int((invoice_metrics["paid_count"] / invoice_metrics["invoice_count"] * 100) if invoice_metrics["invoice_count"] else 0)
    collection_rate = max(0, min(collection_rate, 100))

    today = timezone.localdate()
    due_soon_end = today + timedelta(days=7)
    urgent_end = today + timedelta(days=14)
    received_due_metrics = received_checks_qs.aggregate(
        overdue=Coalesce(Sum("amount", filter=Q(due_date_gregorian__lt=today)), zero_money),
        due_soon=Coalesce(
            Sum("amount", filter=Q(due_date_gregorian__gte=today, due_date_gregorian__lte=due_soon_end)),
            zero_money,
        ),
    )
    issued_due_metrics = issued_checks_qs.aggregate(
        overdue=Coalesce(Sum("amount", filter=Q(due_date_gregorian__lt=today)), zero_money),
        due_soon=Coalesce(
            Sum("amount", filter=Q(due_date_gregorian__gte=today, due_date_gregorian__lte=due_soon_end)),
            zero_money,
        ),
    )
    overdue_received_total = received_due_metrics["overdue"]
    due_soon_received_total = received_due_metrics["due_soon"]
    overdue_issued_total = issued_due_metrics["overdue"]
    due_soon_issued_total = issued_due_metrics["due_soon"]
    urgent_received_checks = [
        {"check": check, "days_to_due": (check.due_date_gregorian - today).days}
        for check in received_checks_qs.filter(due_date_gregorian__lte=urgent_end)
        .order_by("due_date_gregorian", "id")[:6]
    ]
    urgent_issued_checks = [
        {"check": check, "days_to_due": (check.due_date_gregorian - today).days}
        for check in issued_checks_qs.filter(due_date_gregorian__lte=urgent_end)
        .order_by("due_date_gregorian", "id")[:6]
    ]

    daily_realized_rows = {
        row["transaction_date"]: row
        for row in FinancialTransaction.objects.filter(
            transaction_date__gte=today - timedelta(days=6), transaction_date__lte=today
        ).filter(realized_money_filter).values("transaction_date").annotate(
            incoming=Coalesce(Sum("amount", filter=Q(kind__in=["receipt", "sale"])), zero_money),
            outgoing=Coalesce(Sum("amount", filter=Q(kind__in=["payment", "purchase", "expense", "petty_out", "sale_return"])), zero_money),
        )
    }
    cash_flow_series = []
    for offset in range(6, -1, -1):
        day = today - timedelta(days=offset)
        day_row = daily_realized_rows.get(day) or {}
        incoming = day_row.get("incoming", Decimal("0"))
        outgoing = day_row.get("outgoing", Decimal("0"))
        cash_flow_series.append({
            "date": format_jalali_date(day),
            "incoming": incoming,
            "outgoing": outgoing,
        })
    flow_peak = max([row["incoming"] for row in cash_flow_series] + [row["outgoing"] for row in cash_flow_series] + [Decimal("1")])
    for row in cash_flow_series:
        row["incoming_percent"] = int((row["incoming"] / flow_peak) * 100)
        row["outgoing_percent"] = int((row["outgoing"] / flow_peak) * 100)

    financial_risks = []
    if receivable > 0:
        financial_risks.append({"level": "warning", "title": "مطالبات مشتریان", "amount": receivable, "text": f"{len(unpaid_invoice_rows)} فاکتور دارای مانده باز است."})
    if returned_checks_total > 0:
        financial_risks.append({"level": "danger", "title": "چک برگشتی", "amount": returned_checks_total, "text": f"{returned_checks_count} چک نیاز به پیگیری دارد."})
    if due_soon_issued_total > 0 or overdue_issued_total > 0:
        financial_risks.append({"level": "danger" if overdue_issued_total else "warning", "title": "تعهدات چک صادره", "amount": overdue_issued_total + due_soon_issued_total, "text": "چک‌های سررسیدشده یا نزدیک به سررسید را با مانده بانک تطبیق دهید."})
    if not financial_risks:
        financial_risks.append({"level": "success", "title": "وضعیت کنترل‌شده", "amount": Decimal("0"), "text": "ریسک فوری از بدهی یا چک‌های ثبت‌شده مشاهده نشد."})

    inventory_parts = InventoryPart.objects.filter(is_active=True).select_related("master_item", "legacy_category", "seller").order_by("master_item__name", "legacy_name")
    # Purchase uses the server-side search picker; keep the initial payload
    # small so thousands of stock rows do not block first paint.
    if active_tab == "purchase":
        inventory_parts = inventory_parts[:80]
    purchase_catalog_items = PlatformCatalogItem.objects.filter(
        item_type="part_item", is_active=True
    ).only("id", "name", "code", "category", "parent_name", "compatible_brands", "compatible_models", "part_quality", "has_color_variant", "color_options", "sort_order").order_by("category", "sort_order", "name")
    purchase_device_brands = PlatformCatalogItem.objects.filter(item_type="device_brand", is_active=True).only("id", "name", "sort_order").order_by("sort_order", "name")
    purchase_device_models = PlatformCatalogItem.objects.filter(item_type="device_model", is_active=True).only("id", "name", "parent_name", "sort_order").order_by("parent_name", "sort_order", "name")
    purchase_part_categories = PlatformCatalogItem.objects.filter(item_type="part_category", is_active=True).only("id", "name", "sort_order").order_by("sort_order", "name")
    purchase_colors = PlatformCatalogItem.objects.filter(item_type="device_color", is_active=True).only("id", "name", "sort_order").order_by("sort_order", "name")
    purchase_quality_choices = PlatformCatalogItem.objects.filter(item_type="part_quality", is_active=True).only("id", "name", "sort_order").order_by("sort_order", "name")
    inventory_invoices = InventoryInvoice.objects.filter(
        transaction_date__gte=date_from,
        transaction_date__lte=date_to,
    ).select_related("party").prefetch_related("lines").order_by("-transaction_date", "-id")
    document_page = None
    if active_tab in {"purchase", "sale"}:
        document_type = "purchase" if active_tab == "purchase" else "sale"
        document_page = Paginator(
            inventory_invoices.filter(document_type=document_type), 50
        ).get_page(request.GET.get("page"))
    purchase_item_rows = []
    purchase_movements = (
        InventoryMovement.objects.filter(kind="in", note__startswith="خرید از بخش مالی")
        .select_related("part", "part__master_item", "part__legacy_category")
        .order_by("-created_at")[:80]
    )
    for movement in purchase_movements:
        part = movement.part
        master = part.master_item
        product_bits = [part.name]
        quality_label = part.get_quality_display()
        if quality_label and quality_label != "سایر":
            product_bits.append(quality_label)
        if part.display_color:
            product_bits.append(part.display_color)
        purchase_item_rows.append({
            "movement": movement,
            "parent_brand": movement.parent_brand or part.selected_device_brand or (master.parent_name if master else "") or part.compatible_brands,
            "parent_model": movement.parent_model or part.selected_device_model or part.compatible_models,
            "parent_category": movement.parent_category or (master.category if master else "") or part.category_title,
            "parent_part": movement.parent_part or (master.name if master else part.name),
            "product_name": movement.product_name or " - ".join(bit for bit in product_bits if bit),
            "line_total": (movement.quantity or Decimal("0")) * (movement.unit_price or Decimal("0")),
        })

    preselected_party_id = only_digits(request.GET.get("party"))
    preselected_party = AccountParty.objects.filter(id=preselected_party_id).first() if preselected_party_id else None
    preselected_customer = None
    prefill_transaction_amount = Decimal("0")
    prefill_transaction_description = ""
    if preselected_party:
        party_finance = party_financial_numbers(preselected_party)
        if active_tab == "payment":
            prefill_transaction_amount = party_finance["credit"]
            prefill_transaction_description = f"پرداخت بابت تسویه بستانکاری {preselected_party.name}"
        else:
            prefill_transaction_amount = party_finance["debt"]
            prefill_transaction_description = f"دریافت بابت تسویه بدهی {preselected_party.name}"
    customer_id = only_digits(request.GET.get("customer_id"))
    if customer_id:
        preselected_customer = Customer.objects.filter(id=customer_id).first()
        if preselected_customer:
            preselected_party = account_party_for_customer(preselected_customer)
            preselected_party_id = str(preselected_party.id)
            prefill_transaction_amount = customer_debt_amount(preselected_customer)
            prefill_transaction_description = f"دریافت بابت تسویه بدهی مشتری {preselected_customer.name}"

    petty_rows = []
    petty_period_totals = {}
    for row in transactions.filter(petty_cash__isnull=False).values("petty_cash_id", "kind").annotate(total=Sum("amount")):
        bucket = petty_period_totals.setdefault(row["petty_cash_id"], {"in": Decimal("0"), "out": Decimal("0")})
        if row["kind"] == "petty_in":
            bucket["in"] += row["total"] or Decimal("0")
        elif row["kind"] == "petty_out":
            bucket["out"] += row["total"] or Decimal("0")
    for petty in petty_funds_qs:
        bucket = petty_period_totals.get(petty.pk, {"in": Decimal("0"), "out": Decimal("0")})
        petty_in, petty_out = bucket["in"], bucket["out"]
        balance = petty.current_balance if petty.balance_is_initialized else ledger_petty_balance(petty)
        petty_balance += balance
        petty_rows.append(
            {
                "petty": petty,
                "in_total": petty_in,
                "out_total": petty_out,
                "balance": balance,
            }
        )

    cashbox_rows = []
    cashbox_period_totals = {}
    for row in transactions.filter(cash_box__isnull=False).values("cash_box_id", "kind").annotate(total=Sum("amount")):
        bucket = cashbox_period_totals.setdefault(row["cash_box_id"], {"in": Decimal("0"), "out": Decimal("0")})
        if row["kind"] in {"receipt", "sale", "cash_withdrawal"}:
            bucket["in"] += row["total"] or Decimal("0")
        elif row["kind"] in {"payment", "purchase", "expense", "sale_return", "cash_deposit"}:
            bucket["out"] += row["total"] or Decimal("0")
    for cash_box in cash_boxes_qs:
        bucket = cashbox_period_totals.get(cash_box.pk, {"in": Decimal("0"), "out": Decimal("0")})
        balance = cash_box.current_balance if cash_box.balance_is_initialized else ledger_cash_balance(cash_box)
        cash_balance += balance
        cashbox_rows.append({
            "cash_box": cash_box,
            "in_total": bucket["in"],
            "out_total": bucket["out"],
            "balance": balance,
        })
    cashbox_reconciliations = CashBoxReconciliation.objects.select_related("cash_box", "created_by").order_by("-reconciliation_date", "-id")[:30]
    total_liquidity = bank_balance + petty_balance + cash_balance

    organization = getattr(request, "organization", None)
    personal_payment_enabled = False
    personal_payment_link = None
    personal_payment_url = ""
    personal_zarinpal_gateway = None
    personal_payment_ready = False
    with public_schema_context():
        financial_help = PlatformHelpSetting.current()
    if organization:
        financial_backup_settings = dict(getattr(organization, "metadata", {}) or {})
        personal_payment_enabled = bool({"accounting", "online-payment"} & set(active_module_codes_for(organization)))
        personal_zarinpal_gateway = PaymentGatewaySetting.all_objects.filter(
            organization=organization,
            gateway="zarinpal",
        ).first()
        with public_schema_context():
            personal_payment_link = PersonalPaymentLink.objects.filter(organization=organization).first()
            if personal_payment_link:
                personal_payment_url = request.build_absolute_uri(
                    reverse("personal_payment_page", kwargs={"public_id": personal_payment_link.public_id})
                )
        personal_payment_ready = bool(
            personal_payment_link
            and personal_payment_link.is_active
            and personal_zarinpal_gateway
            and personal_zarinpal_gateway.is_active
            and personal_zarinpal_gateway.is_configured
        )

    financial_setup_complete = bool(
        FiscalYear.objects.filter(status="open").exists()
        and banks_qs.exists()
        and cash_boxes_qs.exists()
        and card_readers_qs.exists()
        and expense_categories_qs.exists()
        and parties_qs.exists()
    )

    return render(
        request,
        "billing/financial.html",
        {
            "active_tab": active_tab,
            "financial_setup_complete": financial_setup_complete,
            "revenue": revenue,
            "cash_in": cash_in,
            "receivable": receivable,
            "largest_debts": unpaid_invoice_rows[:6],
            "part_buy": part_buy,
            "part_profit": part_profit,
            "technician_fee": technician_fee,
            "shop_profit": shop_profit,
            "extra_cost": extra_cost,
            "gross_profit": gross_profit,
            "direct_costs": direct_costs,
            "operating_cost": operating_cost,
            "operating_expenses": operating_expenses,
            "net_profit": net_profit,
            "invoice_count": invoice_metrics["invoice_count"],
            "paid_count": invoice_metrics["paid_count"],
            "unpaid_count": invoice_metrics["unpaid_count"],
            "recent_invoices": period_invoices[:20],
            "selected_period": selected_period,
            "date_from": date_from,
            "date_to": date_to,
            "date_from_jalali": format_jalali_date(date_from),
            "date_to_jalali": format_jalali_date(date_to),
            "banks": banks_qs,
            "card_readers": card_readers_qs,
            "iranian_banks": iranian_banks_qs,
            "bank_rows": bank_rows,
            "cash_boxes": cash_boxes_qs,
            "cashbox_rows": cashbox_rows,
            "cashbox_reconciliations": cashbox_reconciliations,
            "cash_balance": cash_balance,
            "cashbox_transactions": transaction_page.object_list if active_tab == "cashbox" else [],
            "parties": parties_qs,
            "party_page": party_page,
            "party_q": party_q,
            "party_kind": party_kind,
            "preselected_party_id": preselected_party_id,
            "preselected_party": preselected_party,
            "preselected_customer": preselected_customer,
            "prefill_transaction_amount": prefill_transaction_amount,
            "prefill_transaction_description": prefill_transaction_description,
            "expense_categories": expense_categories_qs,
            "all_expense_categories": ExpenseCategory.objects.order_by("title"),
            "petty_funds": petty_funds_qs,
            "checkbooks": checkbooks_qs,
            "petty_rows": petty_rows,
            "transactions": transactions[:20],
            "receipt_transactions": transaction_page.object_list if active_tab == "receipt" else [],
            "payment_transactions": transaction_page.object_list if active_tab == "payment" else [],
            "transaction_page": transaction_page,
            "expense_transactions": transaction_page.object_list if active_tab == "expense" else [],
            "purchase_transactions": transactions.filter(kind="purchase")[:12],
            "purchase_item_rows": purchase_item_rows,
            "sale_transactions": transactions.filter(kind="sale")[:12],
            "purchase_inventory_invoices": document_page.object_list if active_tab == "purchase" else [],
            "sale_inventory_invoices": document_page.object_list if active_tab == "sale" else [],
            "document_page": document_page,
            "purchase_total": purchase_total,
            "sale_total": sale_total,
            "sale_return_total": sale_return_total,
            "inventory_parts": inventory_parts,
            "purchase_catalog_items": purchase_catalog_items,
            "purchase_device_brands": purchase_device_brands,
            "purchase_device_models": purchase_device_models,
            "purchase_part_categories": purchase_part_categories,
            "purchase_colors": purchase_colors,
            "purchase_quality_choices": purchase_quality_choices,
            "petty_transactions": transaction_page.object_list if active_tab == "petty" else [],
            "checks": check_rows,
            "check_page": check_page,
            "received_checks": open_received_checks,
            "issued_checks": issued_checks,
            "spent_checks": spent_checks,
            "returned_checks": returned_checks,
            "cashed_checks": cashed_checks,
            "received_checks_total": received_checks_total,
            "issued_checks_total": issued_checks_total,
            "spent_checks_total": spent_checks_total,
            "returned_checks_total": returned_checks_total,
            "cashed_checks_total": cashed_checks_total,
            "received_checks_count": received_checks_count,
            "issued_checks_count": issued_checks_count,
            "spent_checks_count": spent_checks_count,
            "returned_checks_count": returned_checks_count,
            "cashed_checks_count": cashed_checks_count,
            "party_debt_total": party_debt_total,
            "net_cash_flow": net_cash_flow,
            "total_liquidity": total_liquidity,
            "collection_rate": collection_rate,
            "overdue_received_total": overdue_received_total,
            "due_soon_received_total": due_soon_received_total,
            "overdue_issued_total": overdue_issued_total,
            "due_soon_issued_total": due_soon_issued_total,
            "urgent_received_checks": urgent_received_checks[:6],
            "urgent_issued_checks": urgent_issued_checks[:6],
            "cash_flow_series": cash_flow_series,
            "financial_risks": financial_risks,
            "active_checkbooks_count": checkbooks_qs.count(),
            "check_filters": check_filters,
            "check_search_performed": check_search_performed,
            "check_status_choices": Check.STATUS,
            "receipts": receipts,
            "payments": payments,
            "expenses": expenses,
            "petty_in_total": petty_in_total,
            "petty_out_total": petty_out_total,
            "bank_balance": bank_balance,
            "petty_balance": petty_balance,
            "today_jalali": format_jalali_date(timezone.localtime(timezone.now())),
            "personal_payment_enabled": personal_payment_enabled,
            "personal_payment_link": personal_payment_link,
            "personal_payment_url": personal_payment_url,
            "personal_zarinpal_gateway": personal_zarinpal_gateway,
            "personal_payment_ready": personal_payment_ready,
            "financial_help": financial_help,
            "financial_backup_email": financial_backup_settings.get("financial_backup_email", ""),
            "financial_backup_enabled": bool(financial_backup_settings.get("financial_backup_enabled")),
            "check_discount_monthly_rate": financial_backup_settings.get("check_discount_monthly_rate", 2),
        },
    )


@login_required(login_url="/login/")
@financial_access_required
def inventory_invoice_print(request, invoice_id):
    invoice = get_object_or_404(
        InventoryInvoice.objects.select_related("party", "organization", "created_by").prefetch_related("lines__part"),
        pk=invoice_id,
    )
    workshop = WorkshopProfile.for_organization(invoice.organization) if invoice.organization_id else WorkshopProfile.current()
    workshop_party = {
        "name": workshop.brand_name or workshop.name or getattr(invoice.organization, "name", "تعمیرگاه"),
        "national_id": workshop.national_id or getattr(invoice.organization, "national_id", ""),
        "phone": workshop.mobile or workshop.phone or workshop.support_phone or getattr(invoice.organization, "phone", ""),
        "address": workshop.address or getattr(invoice.organization, "address", ""),
    }
    account_party = {
        "name": invoice.party.name if invoice.party_id else "طرف حساب آزاد",
        "national_id": "",
        "phone": invoice.party.phone if invoice.party_id else "",
        "address": invoice.party.note if invoice.party_id else "",
    }
    if invoice.document_type == "purchase":
        seller, buyer = account_party, workshop_party
    else:
        seller, buyer = workshop_party, account_party
    return render(request, "billing/inventory_invoice.html", {
        "invoice": invoice,
        "seller": seller,
        "buyer": buyer,
        "workshop": workshop,
        "back_url": reverse(
            "repairs:inventory_returns"
            if invoice.document_type in {"purchase_return", "sale_return"}
            else ("billing:purchase" if invoice.document_type == "purchase" else "billing:sale")
        ),
    })


@login_required(login_url="/login/")
@financial_access_required
def party_check_average(request, party_id):
    """Read-only weighted maturity report for every check registered to a party."""
    party = get_object_or_404(AccountParty, pk=party_id)
    checks = list(
        Check.objects.filter(status="received", party=party)
        .select_related("party", "spent_to", "bank")
        .distinct()
        .order_by("due_date", "id")
    )
    base_date = timezone.localdate()
    rows = []
    total_amount = Decimal("0")
    weighted_total = Decimal("0")
    for check in checks:
        due_date = parse_jalali_due_date(check.due_date)
        amount = Decimal(check.amount or 0)
        days = (due_date - base_date).days if due_date else None
        total_amount += amount
        if days is not None:
            weighted_total += amount * Decimal(days)
        rows.append({"check": check, "due_date": due_date, "days": days, "amount": amount})
    valid_total = sum((row["amount"] for row in rows if row["days"] is not None), Decimal("0"))
    average_days = round(weighted_total / valid_total) if valid_total else 0
    average_date = base_date + timedelta(days=average_days) if valid_total else None
    organization = getattr(request, "organization", None)
    metadata = dict(getattr(organization, "metadata", {}) or {}) if organization else {}
    try:
        monthly_rate = max(Decimal("0"), Decimal(str(metadata.get("check_discount_monthly_rate", 2))))
    except (ArithmeticError, ValueError, TypeError):
        monthly_rate = Decimal("2")
    discount_profit = (
        total_amount * monthly_rate / Decimal("100") * Decimal(max(0, average_days)) / Decimal("30")
    ).quantize(Decimal("1")) if total_amount else Decimal("0")
    discounted_value = max(Decimal("0"), total_amount - discount_profit)
    for row in rows:
        row["weight_percent"] = round((row["amount"] / total_amount) * 100, 1) if total_amount else 0
    return render(request, "billing/party_check_average.html", {
        "party": party,
        "rows": rows,
        "base_date": base_date,
        "base_date_jalali": format_jalali_date(base_date),
        "total_amount": total_amount,
        "valid_total": valid_total,
        "average_days": average_days,
        "average_date": average_date,
        "average_date_jalali": format_jalali_date(average_date) if average_date else "-",
        "monthly_rate": monthly_rate,
        "discount_profit": discount_profit,
        "discounted_value": discounted_value,
    })


# ---------------- Financial backup XLSX (stdlib only, no external dependency) ----------------
def _xlsx_col_name(index):
    name = ""
    while index:
        index, rem = divmod(index - 1, 26)
        name = chr(65 + rem) + name
    return name


def _xlsx_cell_xml(row_idx, col_idx, value, header=False):
    ref = f"{_xlsx_col_name(col_idx)}{row_idx}"
    style = ' s="1"' if header else ''
    if value is None:
        value = ""
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{ref}"{style}><v>{value}</v></c>'
    value = xml_escape(str(value))
    return f'<c r="{ref}" t="inlineStr"{style}><is><t>{value}</t></is></c>'


def _write_xlsx_sheet(archive, path, rows):
    """Write one worksheet incrementally; rows may be a queryset-backed generator."""
    with archive.open(path, "w") as stream:
        stream.write(
            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            b'<sheetViews><sheetView workbookViewId="0" rightToLeft="1"/></sheetViews><sheetData>'
        )
        for row_index, row in enumerate(rows, start=1):
            pieces = [f'<row r="{row_index}">']
            for column_index, value in enumerate(row, start=1):
                pieces.append(_xlsx_cell_xml(row_index, column_index, value, header=(row_index == 1)))
            pieces.append("</row>")
            stream.write("".join(pieces).encode("utf-8"))
        stream.write(b"</sheetData></worksheet>")


def _write_xlsx_workbook(sheets):
    # Keep small exports in memory, then transparently spill to a temporary
    # file. This prevents a multi-million-row backup from exhausting RAM.
    output = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        z.writestr('[Content_Types].xml', '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>' + ''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1, len(sheets)+1)) + '</Types>')
        z.writestr('_rels/.rels', '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr('xl/_rels/workbook.xml.rels', '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + ''.join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets)+1)) + f'<Relationship Id="rId{len(sheets)+1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
        z.writestr('xl/styles.xml', '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="2"><font><sz val="11"/><name val="Arial"/></font><font><b/><sz val="11"/><name val="Arial"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
        workbook_sheets = []
        for i, (name, rows) in enumerate(sheets, start=1):
            safe = xml_escape(str(name)[:31] or f"Sheet{i}")
            workbook_sheets.append(f'<sheet name="{safe}" sheetId="{i}" r:id="rId{i}"/>')
            _write_xlsx_sheet(z, f'xl/worksheets/sheet{i}.xml', rows)
        z.writestr('xl/workbook.xml', '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><workbookPr/><bookViews><workbookView rightToLeft="1"/></bookViews><sheets>' + ''.join(workbook_sheets) + '</sheets></workbook>')
    output.seek(0)
    return output


@financial_access_required
def financial_backup_excel(request):
    """Download a clean Excel backup of finance data for offline audit/archive."""
    organization = getattr(request, "organization", None)
    if request.method == "POST":
        if not organization or "accounting" not in set(active_module_codes_for(organization)):
            messages.error(request, "تنظیم بک‌آپ خودکار فقط برای پنل دارای ماژول مالی فعال است.")
            return redirect("billing:bank")
        email = (request.POST.get("financial_backup_email") or "").strip()[:254]
        enabled = request.POST.get("financial_backup_enabled") == "on"
        if enabled:
            try:
                validate_email(email)
            except ValidationError:
                messages.error(request, "برای فعال‌سازی بک‌آپ خودکار، ایمیل معتبر وارد کنید.")
                return redirect("billing:bank")
        with public_schema_context(), transaction.atomic():
            current = Organization.objects.select_for_update().get(pk=organization.pk)
            metadata = dict(current.metadata or {})
            metadata["financial_backup_email"] = email
            metadata["financial_backup_enabled"] = enabled
            current.metadata = metadata
            current.save(update_fields=["metadata", "updated_at"])
        messages.success(request, "تنظیمات بک‌آپ خودکار مالی ذخیره شد؛ در حالت فعال، فایل هر هفته ایمیل می‌شود.")
        return redirect("billing:bank")
    def tx_rows():
        yield ["شناسه", "نوع", "روش", "طرف حساب", "بانک", "صندوق نقدی", "تنخواه", "مبلغ", "تاریخ سند", "تاریخ واقعی", "شرح", "زمان ثبت"]
        rows = FinancialTransaction.objects.select_related("party", "bank", "cash_box", "petty_cash").order_by("transaction_date", "id")
        for tx in rows.iterator(chunk_size=2000):
            yield [tx.id, tx.get_kind_display(), tx.get_method_display(), tx.party.name if tx.party_id else "", tx.bank.name if tx.bank_id else "", tx.cash_box.title if tx.cash_box_id else "", tx.petty_cash.title if tx.petty_cash_id else "", tx.amount, tx.document_date, tx.transaction_date.isoformat() if tx.transaction_date else "", tx.description, tx.created_at.strftime("%Y-%m-%d %H:%M")]

    def check_rows():
        yield ["شناسه", "وضعیت", "شماره چک", "مالک/گیرنده", "کد ملی", "بانک", "مبلغ", "تاریخ دریافت", "تاریخ صدور", "سررسید", "بابت", "خرج/واگذار به", "علت برگشت"]
        rows = Check.objects.select_related("party", "spent_to", "bank").order_by("due_date", "id")
        for ch in rows.iterator(chunk_size=2000):
            person = ch.party.name if ch.party_id else (ch.issued_to_name or ch.owner_name)
            national_id = ch.recipient_national_id if ch.status == "issued" else ch.owner_national_id
            yield [ch.id, ch.get_status_display(), ch.number, person, national_id, ch.bank_name or (ch.bank.name if ch.bank_id else ""), ch.amount, ch.received_date, ch.issued_date, ch.due_date, ch.issued_reason or ch.description, ch.spent_to.name if ch.spent_to_id else "", ch.return_reason]

    def bank_rows():
        yield ["شناسه", "بانک", "نام حساب", "شماره حساب", "شماره کارت", "مانده افتتاحیه", "مانده جاری", "فعال"]
        for bank in BankAccount.objects.select_related("bank_ref").order_by("name").iterator(chunk_size=2000):
            yield [bank.id, bank.bank_ref.name if bank.bank_ref_id else "", bank.name, bank.account_number, bank.card_number, bank.opening_balance, bank.current_balance, "بله" if bank.is_active else "خیر"]

    def cashbox_rows_export():
        yield ["شناسه", "صندوق", "مسئول", "مانده افتتاحیه", "مانده جاری", "پیش‌فرض", "فعال"]
        for box in CashBox.objects.order_by("-is_default", "title").iterator(chunk_size=2000):
            yield [box.id, box.title, box.custodian, box.opening_balance, box.current_balance, "بله" if box.is_default else "خیر", "بله" if box.is_active else "خیر"]

    def cashbox_reconciliation_rows():
        yield ["شناسه", "تاریخ", "صندوق", "مانده مورد انتظار", "شمارش فیزیکی", "اختلاف", "اصلاح اعمال شد", "توضیح", "ثبت‌کننده"]
        rows = CashBoxReconciliation.objects.select_related("cash_box", "created_by").order_by("reconciliation_date", "id")
        for rec in rows.iterator(chunk_size=2000):
            yield [rec.id, rec.reconciliation_date.isoformat(), rec.cash_box.title, rec.expected_balance, rec.counted_balance, rec.difference, "بله" if rec.adjustment_applied else "خیر", rec.note, str(rec.created_by or "")]

    def party_rows():
        yield ["شناسه", "نام", "نوع", "موبایل", "مانده افتتاحیه", "مانده جاری", "یادداشت"]
        for party in AccountParty.objects.order_by("kind", "name").iterator(chunk_size=2000):
            yield [party.id, party.name, party.get_kind_display(), party.phone, party.opening_balance, party.current_balance, party.note]

    def invoice_rows():
        yield ["شناسه", "قبض", "مشتری", "دستگاه", "جمع", "تخفیف", "بیعانه", "پرداخت شده", "اعتبار", "تسویه"]
        rows = Invoice.objects.select_related("repair__device__customer").order_by("repair__code")
        for inv in rows.iterator(chunk_size=2000):
            repair = inv.repair
            yield [inv.id, repair.code, repair.device.customer.name, str(repair.device), inv.total_cost, inv.discount_amount, inv.deposit_amount, inv.paid_amount, inv.credit_amount, "بله" if inv.is_paid else "خیر"]

    sheets = [("سندهای مالی", tx_rows()), ("چک‌ها", check_rows()), ("حساب‌های بانکی", bank_rows()), ("صندوق‌های نقدی", cashbox_rows_export()), ("شمارش صندوق", cashbox_reconciliation_rows()), ("طرف حساب‌ها", party_rows()), ("فاکتورها", invoice_rows())]
    content = _write_xlsx_workbook(sheets)
    filename = f"iranfixit-financial-backup-{timezone.localtime(timezone.now()).strftime('%Y%m%d-%H%M')}.xlsx"
    return FileResponse(
        content,
        as_attachment=True,
        filename=filename,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@financial_access_required
def bank_search_api(request):
    query = normalize_digits(request.GET.get("q", "")).strip()
    rows = IranianBank.objects.filter(is_active=True)
    if query:
        rows = rows.filter(Q(name__icontains=query) | Q(code__icontains=query))
    payload = [{"id": row.id, "text": row.name, "code": row.code or ""} for row in rows.order_by("name")[:30]]
    return JsonResponse({"ok": True, "results": payload})


@login_required(login_url="/login/")
@financial_access_required
def financial_transaction_cursor_api(request):
    """Stable keyset pagination for high-volume transaction consumers."""
    limit = min(max(int(only_digits(request.GET.get("limit")) or 50), 1), 100)
    date_to = timezone.localdate()
    date_from = date_to - timedelta(days=29)
    try:
        if request.GET.get("date_from"):
            date_from = date.fromisoformat(request.GET["date_from"])
        if request.GET.get("date_to"):
            date_to = date.fromisoformat(request.GET["date_to"])
    except ValueError:
        return JsonResponse({"ok": False, "message": "بازه تاریخ معتبر نیست."}, status=400)
    if date_from > date_to:
        date_from, date_to = date_to, date_from
    if (date_to - date_from).days > 366:
        return JsonResponse({"ok": False, "message": "بازه API حداکثر ۳۶۶ روز است."}, status=400)
    queryset = FinancialTransaction.objects.filter(
        transaction_date__gte=date_from,
        transaction_date__lte=date_to,
    ).select_related("party", "bank").order_by("-transaction_date", "-id")
    kind = (request.GET.get("kind") or "").strip()
    if kind in dict(FinancialTransaction.KIND):
        queryset = queryset.filter(kind=kind)
    cursor = (request.GET.get("cursor") or "").strip()
    if cursor:
        try:
            cursor_date_text, cursor_id_text = cursor.rsplit(":", 1)
            cursor_date = date.fromisoformat(cursor_date_text)
            cursor_id = int(cursor_id_text)
        except (TypeError, ValueError):
            return JsonResponse({"ok": False, "message": "cursor معتبر نیست."}, status=400)
        queryset = queryset.filter(
            Q(transaction_date__lt=cursor_date)
            | Q(transaction_date=cursor_date, id__lt=cursor_id)
        )
    rows = list(queryset[: limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = f"{rows[-1].transaction_date.isoformat()}:{rows[-1].id}" if has_more and rows else ""
    return JsonResponse({
        "ok": True,
        "results": [
            {
                "id": row.id,
                "kind": row.kind,
                "kind_label": row.get_kind_display(),
                "amount": str(row.amount),
                "method": row.method,
                "party": row.party.name if row.party_id else "",
                "bank": row.bank.name if row.bank_id else "",
                "transaction_date": row.transaction_date.isoformat(),
                "created_at": row.created_at.isoformat(),
                "document_number": row.document_number,
                "description": row.description,
            }
            for row in rows
        ],
        "next_cursor": next_cursor,
    })


@financial_access_required
def fiscal_years(request):
    organization = getattr(request, "organization", None)
    if not organization:
        messages.error(request, "سال مالی فقط در فضای کاری تعمیرگاه قابل مدیریت است.")
        return redirect("billing:dashboard")

    years_qs = FiscalYear.objects.filter(organization=organization)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create":
            start_jalali_text = normalize_digits(request.POST.get("start_date_jalali", "")).strip()
            end_jalali_text = normalize_digits(request.POST.get("end_date_jalali", "")).strip()
            start_date = parse_jalali_date(start_jalali_text)
            end_date = parse_jalali_date(end_jalali_text)
            if not start_date or not end_date:
                messages.error(request, "تاریخ شروع و پایان را با تقویم شمسی انتخاب کنید.")
                return redirect("billing:fiscal_years")
            if end_date < start_date:
                messages.error(request, "پایان سال مالی نمی‌تواند قبل از شروع آن باشد.")
                return redirect("billing:fiscal_years")
            duration = (end_date - start_date).days + 1
            if duration < 300 or duration > 400:
                messages.error(request, "یک سال مالی عادی باید بین ۳۰۰ تا ۴۰۰ روز باشد.")
                return redirect("billing:fiscal_years")
            if years_qs.filter(start_date__lte=end_date, end_date__gte=start_date).exists():
                messages.error(request, "این بازه با یک سال مالی ثبت‌شده هم‌پوشانی دارد.")
                return redirect("billing:fiscal_years")
            if years_qs.filter(status="open").exists():
                messages.error(request, "ابتدا سال مالی باز فعلی را ببندید.")
                return redirect("billing:fiscal_years")
            previous = years_qs.filter(status="closed").order_by("-end_date").first()
            if previous and start_date != previous.end_date + timedelta(days=1):
                messages.error(request, "شروع دوره جدید باید دقیقاً روز بعد از پایان آخرین سال مالی بسته‌شده باشد.")
                return redirect("billing:fiscal_years")
            opening_as_of = start_date - timedelta(days=1)
            opening_banks = BankAccount.objects.filter(organization=organization, is_active=True).order_by("id")
            opening_cash_boxes = CashBox.objects.filter(organization=organization, is_active=True).order_by("id")
            opening_petty_funds = PettyCashFund.objects.filter(organization=organization, is_active=True).order_by("id")
            opening_bank = sum((ledger_bank_balance(bank, as_of=opening_as_of) for bank in opening_banks), Decimal("0"))
            opening_cash = sum((ledger_cash_balance(box, as_of=opening_as_of) for box in opening_cash_boxes), Decimal("0"))
            opening_petty = sum((ledger_petty_balance(fund, as_of=opening_as_of) for fund in opening_petty_funds), Decimal("0"))
            open_invoices = open_invoice_metrics(live_financial_invoices(organization.id))
            opening_receivables = open_invoices["amount"]
            fiscal = FiscalYear.objects.create(
                organization=organization,
                title=normalize_digits(request.POST.get("title", "")).strip() or f"سال مالی {start_jalali_text[:4]}",
                start_date=start_date,
                end_date=end_date,
                status="open",
                opened_by=request.user,
                opening_snapshot={
                    "as_of": opening_as_of.isoformat(),
                    "bank_opening_balance": str(opening_bank),
                    "cashbox_opening_balance": str(opening_cash),
                    "petty_opening_balance": str(opening_petty),
                    "liquidity_opening_balance": str(opening_bank + opening_cash + opening_petty),
                    "bank_accounts": [{"id": row.id, "name": row.name, "balance": str(ledger_bank_balance(row, as_of=opening_as_of))} for row in opening_banks],
                    "cash_boxes": [{"id": row.id, "title": row.title, "balance": str(ledger_cash_balance(row, as_of=opening_as_of))} for row in opening_cash_boxes],
                    "petty_funds": [{"id": row.id, "title": row.title, "balance": str(ledger_petty_balance(row, as_of=opening_as_of))} for row in opening_petty_funds],
                    "receivables_opening_balance": str(opening_receivables),
                    "open_invoice_count": open_invoices["count"],
                    "previous_fiscal_year_id": getattr(previous, "id", None),
                    "previous_closing_snapshot": getattr(previous, "closing_snapshot", {}) or {},
                },
            )
            FinancialTransaction.objects.filter(
                organization=organization,
                fiscal_year__isnull=True,
                transaction_date__gte=fiscal.start_date,
                transaction_date__lte=fiscal.end_date,
            ).update(fiscal_year=fiscal)
            messages.success(request, "سال مالی شمسی باز شد و مانده‌های افتتاحیه ثبت گردید.")

        elif action == "close":
            with transaction.atomic():
                fiscal = get_object_or_404(
                    FiscalYear.objects.select_for_update(),
                    pk=request.POST.get("fiscal_year_id"),
                    organization=organization,
                    status="open",
                )
                if fiscal.end_date > timezone.localdate() and not request.user.is_superuser:
                    messages.error(request, "بستن سال مالی پیش از پایان دوره مجاز نیست.")
                    return redirect("billing:fiscal_years")
                FinancialTransaction.objects.filter(
                    organization=organization,
                    fiscal_year__isnull=True,
                    transaction_date__gte=fiscal.start_date,
                    transaction_date__lte=fiscal.end_date,
                ).update(fiscal_year=fiscal)
                tx = FinancialTransaction.objects.filter(organization=organization, fiscal_year=fiscal)
                totals = {row["kind"]: str(row["total"] or 0) for row in tx.values("kind").annotate(total=Sum("amount"))}
                realized_tx = tx.filter(
                    Q(method__in=["cash", "card", "transfer", "gateway"])
                    | Q(method="check", bank__isnull=False)
                )
                realized = realized_tx.aggregate(
                    incoming=Coalesce(Sum("amount", filter=Q(kind__in=["receipt", "sale"])), Decimal("0"), output_field=DecimalField(max_digits=20, decimal_places=2)),
                    outgoing=Coalesce(Sum("amount", filter=Q(kind__in=["payment", "expense", "purchase", "petty_out", "sale_return"])), Decimal("0"), output_field=DecimalField(max_digits=20, decimal_places=2)),
                )
                receipts = Decimal(realized["incoming"] or 0)
                payments = Decimal(realized["outgoing"] or 0)
                open_invoices = open_invoice_metrics(live_financial_invoices(organization.id))
                receivables = open_invoices["amount"]
                active_banks = BankAccount.objects.filter(organization=organization, is_active=True).order_by("id")
                active_cash_boxes = CashBox.objects.filter(organization=organization, is_active=True).order_by("id")
                active_petty_funds = PettyCashFund.objects.filter(organization=organization, is_active=True).order_by("id")
                bank_closing = sum((ledger_bank_balance(bank, as_of=fiscal.end_date) for bank in active_banks), Decimal("0"))
                cash_closing = sum((ledger_cash_balance(box, as_of=fiscal.end_date) for box in active_cash_boxes), Decimal("0"))
                petty_closing = sum((ledger_petty_balance(fund, as_of=fiscal.end_date) for fund in active_petty_funds), Decimal("0"))
                snapshot = {
                    "transaction_count": tx.count(),
                    "totals_by_kind": totals,
                    "period_receipts": str(receipts),
                    "period_payments": str(payments),
                    "period_net_cash_flow": str(receipts - payments),
                    "open_invoice_count": open_invoices["count"],
                    "open_invoice_amount": str(receivables),
                    "uncleared_check_count": Check.objects.filter(organization=organization).exclude(status__in=["cashed", "returned"]).count(),
                    "bank_closing_balance": str(bank_closing),
                    "cashbox_closing_balance": str(cash_closing),
                    "petty_closing_balance": str(petty_closing),
                    "liquidity_closing_balance": str(bank_closing + cash_closing + petty_closing),
                    "bank_accounts": [{"id": row.id, "name": row.name, "balance": str(ledger_bank_balance(row, as_of=fiscal.end_date))} for row in active_banks],
                    "cash_boxes": [{"id": row.id, "title": row.title, "balance": str(ledger_cash_balance(row, as_of=fiscal.end_date))} for row in active_cash_boxes],
                    "petty_funds": [{"id": row.id, "title": row.title, "balance": str(ledger_petty_balance(row, as_of=fiscal.end_date))} for row in active_petty_funds],
                    "closed_on": timezone.localdate().isoformat(),
                }
                fiscal.status = "closed"
                fiscal.closing_snapshot = snapshot
                fiscal.closing_note = normalize_digits(request.POST.get("closing_note", "")).strip()
                fiscal.closed_by = request.user
                fiscal.closed_at = timezone.now()
                fiscal.save(update_fields=["status", "closing_snapshot", "closing_note", "closed_by", "closed_at", "updated_at"])
            messages.success(request, "سال مالی قفل شد؛ اسناد این دوره دیگر قابل ویرایش مستقیم نیستند.")
        return redirect("billing:fiscal_years")

    years = years_qs.select_related("opened_by", "closed_by").order_by("-start_date")
    latest = years.first()
    suggested_start = latest.end_date + timedelta(days=1) if latest else timezone.localdate()
    try:
        import jdatetime
        js = jdatetime.date.fromgregorian(date=suggested_start)
        # Compute the end date in Gregorian space, then convert back to Jalali.
        # This avoids relying on a non-existent jdatetime.timedelta and also
        # handles leap years safely.
        try:
            next_jalali_start = jdatetime.date(js.year + 1, js.month, js.day)
        except ValueError:
            # Esfand 30 does not exist in every Jalali year.
            next_jalali_start = jdatetime.date(js.year + 1, js.month, 29)
        suggested_end = next_jalali_start.togregorian() - timedelta(days=1)
        je = jdatetime.date.fromgregorian(date=suggested_end)
        suggested_start_jalali = f"{js.year:04d}/{js.month:02d}/{js.day:02d}"
        suggested_end_jalali = f"{je.year:04d}/{je.month:02d}/{je.day:02d}"
    except Exception:
        suggested_start_jalali = ""
        suggested_end_jalali = ""
    return render(request, "billing/fiscal_years.html", {
        "years": years,
        "open_year": years.filter(status="open").first(),
        "suggested_start_jalali": suggested_start_jalali,
        "suggested_end_jalali": suggested_end_jalali,
    })
