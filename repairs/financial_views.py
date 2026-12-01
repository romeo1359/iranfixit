"""Warranty, financial reporting, and report export views.

Generated from the former monolithic ``repairs.views`` module.
"""

from .view_support import *
from datetime import date
from django.db.models import Count
from django.db.models.functions import TruncDate, TruncMonth
from .repair_services import *
from .people_views import *

def repair_proforma(request, repair_id):
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"),
        pk=repair_id,
    )
    items = repair.issue_costs.select_related("technician")
    invoice = Invoice.objects.filter(repair=repair).first()
    totals = {
        "part_buy_price": sum((item.part_buy_price for item in items), Decimal("0")),
        "part_profit": sum((item.part_profit for item in items), Decimal("0")),
        "technician_fee": sum((item.technician_fee for item in items), Decimal("0")),
        "shop_profit": sum((item.shop_profit for item in items), Decimal("0")),
        "extra_cost": sum((item.extra_cost for item in items), Decimal("0")),
        "repair_cost": sum((item.repair_cost for item in items), Decimal("0")),
    }
    return render(
        request,
        "repairs/proforma.html",
        {
            "repair": repair,
            "items": items,
            "invoice": invoice,
            "totals": totals,
            "online_link": customer_review_url(request, repair),
        },
    )

def warranty_management(request):
    today = timezone.localdate()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "plan_save":
            plan_id = request.POST.get("plan_id")
            plan = WarrantyPlan.objects.filter(id=plan_id).first() if plan_id else WarrantyPlan()
            title = normalize_digits(request.POST.get("title", "")).strip()
            if not title:
                messages.error(request, "عنوان طرح گارانتی الزامی است.")
                return redirect("repairs:warranties")
            plan.title = title
            plan.duration_days = int(only_digits(request.POST.get("duration_days", "7")) or 7)
            plan.coverage_kind = request.POST.get("coverage_kind", "service")
            plan.terms = normalize_digits(request.POST.get("terms", "")).strip()
            plan.exclusions = normalize_digits(request.POST.get("exclusions", "")).strip()
            plan.is_active = request.POST.get("is_active") == "on"
            plan.is_default = request.POST.get("is_default") == "on"
            plan.save()
            if plan.is_default:
                WarrantyPlan.objects.exclude(id=plan.id).update(is_default=False)
            messages.success(request, "طرح گارانتی ذخیره شد.")
        elif action == "issue_warranty":
            repair_code = normalize_digits(request.POST.get("repair_code", "")).strip()
            repair = Repair.objects.filter(code=repair_code).select_related("device", "device__customer").first()
            if not repair:
                messages.error(request, "شماره قبض پیدا نشد.")
            elif repair.repair_result != "success" or repair.status not in {"done", "delivered"}:
                messages.error(request, "گارانتی فقط برای تعمیر موفق و آماده/تحویل‌شده صادر می‌شود.")
            else:
                plan = WarrantyPlan.objects.filter(id=request.POST.get("plan_id"), is_active=True).first()
                if not plan:
                    messages.error(request, "ابتدا یک طرح فعال انتخاب کنید؛ تعمیرها به صورت پیش‌فرض گارانتی ندارند.")
                    return redirect("repairs:warranties")
                start = parse_jalali_date(request.POST.get("start_jalali")) or parse_iso_date(request.POST.get("start_date")) or timezone.localdate()
                if repair.delivered_at:
                    start = timezone.localtime(repair.delivered_at).date()
                warranty, created = RepairWarranty.objects.get_or_create(
                    repair=repair,
                    defaults={
                        "plan": plan,
                        "start_date": start,
                        "end_date": start + timedelta(days=int(plan.duration_days or 0)),
                        "covered_items": repair_covered_items_text(repair),
                        "terms_snapshot": plan.terms,
                        "exclusions_snapshot": plan.exclusions,
                    },
                )
                if not created:
                    warranty.plan = plan
                    warranty.start_date = start
                    warranty.end_date = start + timedelta(days=int(plan.duration_days or 0))
                    warranty.covered_items = repair_covered_items_text(repair)
                    warranty.terms_snapshot = plan.terms
                    warranty.exclusions_snapshot = plan.exclusions
                    warranty.status = "active"
                    warranty.save()
                if request.POST.get("send_sms") == "on":
                    queue_sms_from_template(request, repair, "delivered_warranty", kind="delivered_warranty_sms", warranty=warranty, force=True)
                messages.success(request, "گارانتی با اقدام صریح کاربر صادر شد.")
        elif action == "renew_warranty":
            warranty = get_object_or_404(RepairWarranty, id=request.POST.get("warranty_id"))
            plan = WarrantyPlan.objects.filter(id=request.POST.get("renewal_plan_id"), is_active=True).first()
            extension_days = int(only_digits(request.POST.get("extension_days")) or (plan.duration_days if plan else 0))
            extension_days = min(max(extension_days, 1), 3650)
            previous_end = warranty.end_date
            base_date = max(previous_end, timezone.localdate())
            warranty.end_date = base_date + timedelta(days=extension_days)
            if plan:
                warranty.plan = plan
                warranty.terms_snapshot = plan.terms
                warranty.exclusions_snapshot = plan.exclusions
            warranty.status = "active"
            warranty.void_reason = ""
            warranty.save()
            WarrantyRenewal.objects.create(
                warranty=warranty,
                previous_end_date=previous_end,
                new_end_date=warranty.end_date,
                extension_days=extension_days,
                note=normalize_digits(request.POST.get("renewal_note", "")).strip()[:300],
                created_by=request.user,
            )
            if request.POST.get("send_sms") == "on":
                queue_sms_from_template(request, warranty.repair, "warranty_renewed", kind="warranty_renewed", warranty=warranty, force=True)
            messages.success(request, f"گارانتی تا {format_jalali_date(warranty.end_date)} تمدید شد.")
        elif action == "void_warranty":
            warranty = get_object_or_404(RepairWarranty, id=request.POST.get("warranty_id"))
            warranty.status = "void"
            warranty.void_reason = normalize_digits(request.POST.get("void_reason", "")).strip()
            warranty.save(update_fields=["status", "void_reason", "updated_at"])
            if request.POST.get("send_sms") == "on":
                queue_sms_from_template(request, warranty.repair, "warranty_voided", kind="warranty_voided", warranty=warranty, force=True)
            messages.success(request, "گارانتی باطل شد.")
        elif action == "create_claim":
            warranty = get_object_or_404(RepairWarranty, id=request.POST.get("warranty_id"))
            issue = normalize_digits(request.POST.get("customer_issue", "")).strip()
            if issue:
                claim = WarrantyClaim.objects.create(warranty=warranty, customer_issue=issue)
                warranty.status = "claimed"
                warranty.save(update_fields=["status", "updated_at"])
                log_internal_notification_once(warranty.repair, "warranty_claim", f"مراجعه گارانتی برای قبض {warranty.repair.code}: {issue}", reverse("repairs:warranty_detail", args=[warranty.id]))
                if request.POST.get("send_sms") == "on":
                    queue_sms_from_template(request, warranty.repair, "warranty_claim_registered", kind="warranty_claim", warranty=warranty, force=True)
                messages.success(request, "مراجعه گارانتی ثبت شد.")
            else:
                messages.error(request, "شرح ایراد مراجعه الزامی است.")
        elif action == "queue_expiring_warranties":
            today = timezone.localdate()
            created = 0
            qs = RepairWarranty.objects.filter(status__in=["active", "claimed"], end_date__gte=today, end_date__lte=today + timedelta(days=14)).select_related("repair", "repair__device", "repair__device__customer")
            for warranty in qs:
                if RepairNotification.objects.filter(repair=warranty.repair, kind="warranty_expiring", channel="sms", delivery_status="queued").exists():
                    continue
                if queue_sms_from_template(request, warranty.repair, "warranty_expiring", kind="warranty_expiring", warranty=warranty, force=True):
                    created += 1
            messages.success(request, f"{created} پیامک یادآوری پایان گارانتی در صف قرار گرفت.")
        return redirect("repairs:warranties")

    status_filter = request.GET.get("status") or ""
    validity_filter = request.GET.get("validity") or ""
    q = normalize_digits(request.GET.get("q", "")).strip()
    warranties = RepairWarranty.objects.select_related("repair", "repair__device", "repair__device__customer", "plan").order_by("-created_at")
    if status_filter:
        warranties = warranties.filter(status=status_filter)
    if validity_filter == "valid":
        warranties = warranties.filter(status__in=["active", "claimed"], end_date__gt=today + timedelta(days=14))
    elif validity_filter == "expiring":
        warranties = warranties.filter(status__in=["active", "claimed"], end_date__gte=today, end_date__lte=today + timedelta(days=14))
    elif validity_filter == "expired":
        warranties = warranties.filter(Q(status="expired") | Q(end_date__lt=today))
    if q:
        warranties = warranties.filter(Q(code__icontains=q) | Q(repair__code__icontains=q) | Q(repair__device__customer__name__icontains=q) | Q(repair__device__customer__phone__icontains=q))
    expiring = RepairWarranty.objects.filter(status__in=["active", "claimed"], end_date__gte=today, end_date__lte=today + timedelta(days=14)).select_related("repair", "repair__device", "repair__device__customer")
    open_claims = WarrantyClaim.objects.filter(status__in=["open", "accepted"]).select_related("warranty", "warranty__repair", "warranty__repair__device", "warranty__repair__device__customer")
    eligible_repairs = Repair.objects.filter(
        repair_result="success", status__in=["done", "delivered"], warranty__isnull=True,
    ).select_related("device", "device__customer").order_by("-updated_at", "-id")[:300]
    warranty_page = Paginator(warranties, 20).get_page(request.GET.get("page") or 1)
    pagination_query = request.GET.copy()
    pagination_query.pop("page", None)
    return render(request, "repairs/warranties.html", {
        "plans": WarrantyPlan.objects.all(),
        "active_plans": WarrantyPlan.objects.filter(is_active=True),
        "warranties": warranty_page.object_list,
        "page_obj": warranty_page,
        "pagination_query": pagination_query.urlencode(),
        "expiring_warranties": expiring[:20],
        "open_claims": open_claims[:30],
        "eligible_repairs": eligible_repairs,
        "counts": {
            "active": RepairWarranty.objects.filter(status="active", end_date__gte=today).count(),
            "expired": RepairWarranty.objects.filter(Q(status="expired") | Q(end_date__lt=today)).count(),
            "claims": open_claims.count(),
            "plans": WarrantyPlan.objects.filter(is_active=True).count(),
        },
        "status_choices": RepairWarranty.STATUS,
        "claim_status_choices": WarrantyClaim.STATUS,
        "coverage_choices": WarrantyPlan.COVERAGE_KIND,
        "filters": {"status": status_filter, "validity": validity_filter, "q": q},
        "today_iso": today.isoformat(),
        "today_jalali": format_jalali_date(today),
    })

def warranty_detail(request, warranty_id):
    warranty = get_object_or_404(RepairWarranty.objects.select_related("repair", "repair__device", "repair__device__customer", "plan"), id=warranty_id)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "claim_update":
            claim = get_object_or_404(WarrantyClaim, id=request.POST.get("claim_id"), warranty=warranty)
            claim.status = request.POST.get("status", claim.status)
            claim.inspection_result = normalize_digits(request.POST.get("inspection_result", claim.inspection_result)).strip()
            claim.resolution = normalize_digits(request.POST.get("resolution", claim.resolution)).strip()
            claim.covered_amount = normalize_money(request.POST.get("covered_amount"))
            claim.save()
            if claim.status == "resolved" and not warranty.claims.filter(status__in=["open", "accepted"]).exists():
                warranty.status = "resolved"
                warranty.save(update_fields=["status", "updated_at"])
            messages.success(request, "مراجعه گارانتی بروزرسانی شد.")
        elif action == "queue_sms":
            queue_sms_from_template(request, warranty.repair, "delivered_warranty", kind="delivered_warranty_sms", warranty=warranty, force=True)
            messages.success(request, "پیامک گارانتی دوباره در صف قرار گرفت.")
        return redirect("repairs:warranty_detail", warranty_id=warranty.id)
    return render(request, "repairs/warranty_detail.html", {"warranty": warranty, "claims": warranty.claims.all(), "renewals": warranty.renewals.all(), "claim_status_choices": WarrantyClaim.STATUS})

def _cost_per_model_rows(repairs):
    repair_list = list(repairs)
    repair_ids = [repair.id for repair in repair_list]
    invoices = {
        invoice.repair_id: invoice
        for invoice in Invoice.objects.filter(repair_id__in=repair_ids)
    }
    costs = {}
    for item in RepairIssueCost.objects.filter(repair_id__in=repair_ids):
        bucket = costs.setdefault(item.repair_id, Decimal("0"))
        costs[item.repair_id] = bucket + safe_money(item.part_buy_price) + safe_money(item.technician_fee) + safe_money(item.extra_cost)

    grouped = {}
    for repair in repair_list:
        brand = (repair.device.brand or "بدون برند").strip()
        model = (repair.device.model or "بدون مدل").strip()
        row = grouped.setdefault((brand, model), {
            "brand": brand, "model": model, "count": 0, "success": 0,
            "revenue": Decimal("0"), "total_cost": Decimal("0"), "profit": Decimal("0"),
        })
        row["count"] += 1
        row["success"] += int(repair.repair_result == "success")
        invoice = invoices.get(repair.id)
        if invoice:
            amounts = invoice_amounts(invoice, repair)
            row["revenue"] += max_zero(amounts["total"] - amounts["discount"])
        row["total_cost"] += costs.get(repair.id, Decimal("0"))

    rows = []
    for row in grouped.values():
        row["profit"] = row["revenue"] - row["total_cost"]
        row["avg_cost"] = row["total_cost"] / row["count"] if row["count"] else Decimal("0")
        row["success_rate"] = round(row["success"] * 100 / row["count"]) if row["count"] else 0
        row["margin"] = round(row["profit"] * 100 / row["revenue"]) if row["revenue"] else 0
        rows.append(row)
    rows.sort(key=lambda item: (item["count"], item["revenue"]), reverse=True)
    max_value = max((max(row["revenue"], row["total_cost"]) for row in rows), default=Decimal("1")) or Decimal("1")
    for row in rows:
        row["revenue_pct"] = round(row["revenue"] * 100 / max_value)
        row["cost_pct"] = round(row["total_cost"] * 100 / max_value)
    return rows

def _reports_pdf_response(start, end, repair_list, model_rows, invoice_map):
    from PIL import Image, ImageDraw, ImageFont

    font_path = Path(settings.BASE_DIR) / "repairs" / "static" / "repairs" / "fonts" / "Vazirmatn-Regular.ttf"
    bold_path = Path(settings.BASE_DIR) / "repairs" / "static" / "repairs" / "fonts" / "Vazirmatn-Bold.ttf"
    regular = ImageFont.truetype(str(font_path), 26)
    small = ImageFont.truetype(str(font_path), 20)
    bold = ImageFont.truetype(str(bold_path if bold_path.exists() else font_path), 34)
    pages = []

    def new_page(title):
        image = Image.new("RGB", (1240, 1754), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, 1240, 120), fill="#17324d")
        _draw_rtl(draw, (1170, 58), title, bold, "white")
        pages.append((image, draw))
        return draw, 165

    def add_row(draw, y, label, value, fill="#172033"):
        if y > 1660:
            draw, y = new_page("ادامه گزارش مدیریتی")
        draw.rounded_rectangle((70, y - 10, 1170, y + 48), radius=10, fill="#f4f7fa")
        _draw_rtl(draw, (1140, y + 18), str(label), small, fill)
        _draw_rtl(draw, (500, y + 18), str(value), small, "#0f766e")
        return draw, y + 68

    draw, y = new_page("گزارش مدیریتی تعمیرگاه")
    summary = [
        ("بازه گزارش", f"{format_jalali_date(start)} تا {format_jalali_date(end)}"),
        ("تعداد پذیرش", len(repair_list)),
        ("تعمیر موفق", sum(1 for repair in repair_list if repair.repair_result == "success")),
        ("تعمیر ناموفق", sum(1 for repair in repair_list if repair.repair_result in {"failed", "no_action"})),
        ("جمع درآمد ثبت شده", f"{money_display(sum((safe_money(inv.total_cost) for inv in invoice_map.values()), Decimal('0')))} تومان"),
        ("مانده مطالبات", f"{money_display(sum((invoice_amounts(inv, inv.repair)['payable'] for inv in invoice_map.values()), Decimal('0')))} تومان"),
    ]
    for label, value in summary:
        draw, y = add_row(draw, y, label, value)

    y += 30
    _draw_rtl(draw, (1170, y), "هزینه‌یابی بر اساس مدل گوشی", bold, "#172033")
    y += 60
    for row in model_rows[:30]:
        value = f"{row['count']} پذیرش | هزینه {money_display(row['avg_cost'])} | سود {money_display(row['profit'])}"
        draw, y = add_row(draw, y, f"{row['brand']} {row['model']}", value)

    draw, y = new_page("جزئیات پذیرش‌ها")
    for repair in repair_list[:120]:
        invoice = invoice_map.get(repair.id)
        value = f"{status_label(repair.status)} | {money_display(safe_money(invoice.total_cost) if invoice else 0)} تومان"
        draw, y = add_row(draw, y, f"{repair.code} | {repair.device.customer.name} | {repair.device.brand} {repair.device.model}", value)

    buffer = io.BytesIO()
    first, *rest = [page[0] for page in pages]
    first.save(buffer, format="PDF", save_all=True, append_images=rest, resolution=150)
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    export_stamp = timezone.localtime(timezone.now()).strftime("%Y%m%d-%H%M")
    response["Content-Disposition"] = f'attachment; filename="iranfixit-reports-{export_stamp}.pdf"'
    return response

def _draw_rtl(draw, position, text, font, fill):
    try:
        draw.text(position, str(text), font=font, fill=fill, anchor="ra", direction="rtl")
    except (KeyError, ValueError):
        draw.text(position, _shape_rtl_text(str(text)), font=font, fill=fill, anchor="ra")

_ARABIC_FORMS = {
    "آ": (0xFE81, 0xFE82), "ا": (0xFE8D, 0xFE8E), "ب": (0xFE8F, 0xFE90, 0xFE91, 0xFE92),
    "پ": (0xFB56, 0xFB57, 0xFB58, 0xFB59), "ت": (0xFE95, 0xFE96, 0xFE97, 0xFE98),
    "ث": (0xFE99, 0xFE9A, 0xFE9B, 0xFE9C), "ج": (0xFE9D, 0xFE9E, 0xFE9F, 0xFEA0),
    "چ": (0xFB7A, 0xFB7B, 0xFB7C, 0xFB7D), "ح": (0xFEA1, 0xFEA2, 0xFEA3, 0xFEA4),
    "خ": (0xFEA5, 0xFEA6, 0xFEA7, 0xFEA8), "د": (0xFEA9, 0xFEAA), "ذ": (0xFEAB, 0xFEAC),
    "ر": (0xFEAD, 0xFEAE), "ز": (0xFEAF, 0xFEB0), "ژ": (0xFB8A, 0xFB8B),
    "س": (0xFEB1, 0xFEB2, 0xFEB3, 0xFEB4), "ش": (0xFEB5, 0xFEB6, 0xFEB7, 0xFEB8),
    "ص": (0xFEB9, 0xFEBA, 0xFEBB, 0xFEBC), "ض": (0xFEBD, 0xFEBE, 0xFEBF, 0xFEC0),
    "ط": (0xFEC1, 0xFEC2, 0xFEC3, 0xFEC4), "ظ": (0xFEC5, 0xFEC6, 0xFEC7, 0xFEC8),
    "ع": (0xFEC9, 0xFECA, 0xFECB, 0xFECC), "غ": (0xFECD, 0xFECE, 0xFECF, 0xFED0),
    "ف": (0xFED1, 0xFED2, 0xFED3, 0xFED4), "ق": (0xFED5, 0xFED6, 0xFED7, 0xFED8),
    "ک": (0xFB8E, 0xFB8F, 0xFB90, 0xFB91), "ك": (0xFED9, 0xFEDA, 0xFEDB, 0xFEDC),
    "گ": (0xFB92, 0xFB93, 0xFB94, 0xFB95), "ل": (0xFEDD, 0xFEDE, 0xFEDF, 0xFEE0),
    "م": (0xFEE1, 0xFEE2, 0xFEE3, 0xFEE4), "ن": (0xFEE5, 0xFEE6, 0xFEE7, 0xFEE8),
    "و": (0xFEE9, 0xFEEA), "ه": (0xFEEB, 0xFEEC, 0xFEED, 0xFEEE),
    "ی": (0xFBFC, 0xFBFD, 0xFBFE, 0xFBFF), "ي": (0xFEF1, 0xFEF2, 0xFEF3, 0xFEF4),
    "ى": (0xFEEF, 0xFEF0), "ئ": (0xFE89, 0xFE8A, 0xFE8B, 0xFE8C),
    "ؤ": (0xFE85, 0xFE86), "ة": (0xFE93, 0xFE94), "ء": (0xFE80,),
}

def _shape_rtl_text(value):
    chars = list(value)
    shaped = []
    for index, char in enumerate(chars):
        forms = _ARABIC_FORMS.get(char)
        if not forms:
            shaped.append(char)
            continue
        previous = _ARABIC_FORMS.get(chars[index - 1]) if index else None
        following = _ARABIC_FORMS.get(chars[index + 1]) if index + 1 < len(chars) else None
        joins_previous = bool(previous and len(previous) == 4 and len(forms) >= 2)
        joins_following = bool(following and len(forms) == 4 and len(following) >= 2)
        form_index = 3 if joins_previous and joins_following else 1 if joins_previous else 2 if joins_following else 0
        shaped.append(chr(forms[form_index] if form_index < len(forms) else forms[0]))
    visual = "".join(reversed(shaped))
    return re.sub(r"[A-Za-z0-9۰-۹٠-٩][A-Za-z0-9۰-۹٠-٩.,/%:+-]*", lambda match: match.group(0)[::-1], visual)

def reports_dashboard(request):
    organization = panel_organization_for_feature(request.user, request)
    today = timezone.localdate()
    start, end = report_date_filters(request)
    status_filter = (request.GET.get("status") or "").strip()
    technician_filter = only_digits(request.GET.get("technician"))
    repairs = Repair.objects.select_related("device", "device__customer").filter(created_at__date__gte=start, created_at__date__lte=end)
    if organization:
        repairs = repairs.filter(organization=organization)
    if status_filter in dict(Repair.STATUS): repairs = repairs.filter(status=status_filter)
    if technician_filter: repairs = repairs.filter(issue_costs__technician_id=technician_filter).distinct()
    invoices = live_financial_invoices(getattr(organization, "id", None)).select_related(
        "repair", "repair__device", "repair__device__customer"
    ).filter(repair__in=repairs)
    transactions = FinancialTransaction.objects.filter(transaction_date__gte=start, transaction_date__lte=end)
    total_debt = sum((invoice_amounts(i, i.repair)["payable"] for i in invoices if not i.is_paid), Decimal("0"))
    realized_filter = Q(method__in=["cash", "card", "transfer", "gateway"]) | Q(method="check", bank__isnull=False)
    total_receipts = transactions.filter(realized_filter, kind="receipt").aggregate(total=Sum("amount")).get("total") or Decimal("0")
    total_expenses = transactions.filter(kind__in=["payment", "expense", "petty_out", "purchase"]).aggregate(total=Sum("amount")).get("total") or Decimal("0")
    issue_costs = RepairIssueCost.objects.filter(repair__in=repairs).select_related("repair")
    feedbacks = RepairFeedback.objects.filter(repair__in=repairs)
    customer_feedbacks = feedbacks.filter(customer_score__gt=0)
    workshop_feedbacks = feedbacks.filter(workshop_customer_score__gt=0)
    feedback_stats = {
        "customer_avg": round(customer_feedbacks.aggregate(avg=Avg("customer_score")).get("avg") or 0, 1),
        "customer_count": customer_feedbacks.count(),
        "workshop_avg": round(workshop_feedbacks.aggregate(avg=Avg("workshop_customer_score")).get("avg") or 0, 1),
        "workshop_count": workshop_feedbacks.count(),
    }
    model_cost_rows = _cost_per_model_rows(repairs)

    chart_colors = ["#2563eb", "#14b8a6", "#f59e0b", "#8b5cf6", "#ef4444", "#06b6d4", "#84cc16", "#f97316"]
    brand_rows = list(
        repairs.values("device__brand")
        .annotate(count=Count("id"))
        .order_by("-count", "device__brand")[:8]
    )
    brand_total = sum(row["count"] for row in brand_rows)
    gradient_parts, cursor_pct = [], 0.0
    for index, row in enumerate(brand_rows):
        row["label"] = (row.pop("device__brand") or "بدون برند").strip()
        row["color"] = chart_colors[index % len(chart_colors)]
        row["percent"] = round(row["count"] * 100 / brand_total, 1) if brand_total else 0
        end_pct = cursor_pct + row["percent"]
        gradient_parts.append(f'{row["color"]} {cursor_pct:.1f}% {end_pct:.1f}%')
        cursor_pct = end_pct
    brand_chart_gradient = ", ".join(gradient_parts) if gradient_parts else "#e2e8f0 0 100%"

    issue_rows = list(
        issue_costs.exclude(title="").values("title")
        .annotate(count=Count("repair_id", distinct=True))
        .order_by("-count", "title")[:12]
    )
    max_issue_count = max((row["count"] for row in issue_rows), default=1)
    for row in issue_rows:
        row["percent"] = round(row["count"] * 100 / max_issue_count) if max_issue_count else 0

    status_counts = dict(repairs.values("status").annotate(count=Count("id")).values_list("status", "count"))
    status_rows = [
        {"value": value, "label": status_label(value), "count": status_counts.get(value, 0)}
        for value, _label in Repair.STATUS
    ]
    max_status = max([r["count"] for r in status_rows] or [1])
    for row in status_rows: row["percent"] = round(row["count"] * 100 / max_status) if max_status else 0

    technician_rows = []
    technicians = list(Technician.all_objects.filter(organization_id=getattr(organization, "id", None)))
    technician_items = RepairIssueCost.objects.filter(
        technician_id__in=[tech.id for tech in technicians], repair__in=repairs
    ).select_related("repair", "technician")
    items_by_technician = {}
    for item in technician_items:
        items_by_technician.setdefault(item.technician_id, []).append(item)
    for tech in technicians:
        items = items_by_technician.get(tech.id, [])
        if not items:
            continue
        payable = sum((technician_item_payable(tech, item) for item in items), Decimal("0"))
        success = sum(1 for item in items if technician_item_bucket(item) == "success")
        item_count = len(items)
        rate = round(success * 100 / item_count)
        technician_rows.append({
            "technician": tech, "count": item_count, "success": success,
            "success_rate": rate, "payable": payable,
        })
    technician_rows.sort(key=lambda x: (x["success_rate"], x["success"]), reverse=True)

    # Build the debtor preview in batches instead of issuing invoice, party, and
    # ledger queries once per customer. The role-selection and balance rules
    # mirror customer_debt_amount/customer_account_ledger.
    from django.db.models import Case, DecimalField, When
    from django.db.models.functions import Coalesce, Greatest

    customers = list(Customer.objects.all().only("id", "name", "phone", "organization_id"))
    customers_by_org = {}
    normalized_phones = set()
    for customer in customers:
        customers_by_org.setdefault(customer.organization_id, []).append(customer)
        phone = normalize_phone(customer.phone)
        if phone:
            normalized_phones.add(phone)

    money_field = DecimalField(max_digits=20, decimal_places=2)
    zero_money = Value(Decimal("0"), output_field=money_field)
    outstanding_expr = Greatest(
        F("total_cost") - F("discount_amount") - F("deposit_amount") - F("paid_amount"),
        zero_money,
        output_field=money_field,
    )
    invoice_debt_by_customer = {}
    for customer_org_id, org_customers in customers_by_org.items():
        customer_ids = [customer.id for customer in org_customers]
        invoice_rows = (
            live_financial_invoices(customer_org_id)
            .filter(is_paid=False, repair__device__customer_id__in=customer_ids)
            .values("repair__device__customer_id")
            .annotate(total=Coalesce(Sum(outstanding_expr), zero_money))
        )
        invoice_debt_by_customer.update({
            row["repair__device__customer_id"]: row["total"]
            for row in invoice_rows
        })

    parties_by_phone = {}
    if normalized_phones:
        for party in AccountParty.objects.filter(
            phone__in=normalized_phones,
            external_organization_id__isnull=True,
        ).order_by("id"):
            parties_by_phone.setdefault(party.phone, []).append(party)

    party_by_phone = {}
    for phone, candidates in parties_by_phone.items():
        selected_party = None
        for kind in ("customer", "colleague"):
            selected_party = next((p for p in candidates if p.kind == kind and p.ledger_only), None)
            if selected_party:
                break
            selected_party = next((p for p in candidates if p.kind == kind), None)
            if selected_party:
                break
        party_by_phone[phone] = selected_party or (candidates[0] if candidates else None)

    ledger_parties = [p for p in party_by_phone.values() if p]
    ledger_balance_by_party = {}
    transaction_party_ids = []
    for party in ledger_parties:
        if party.ledger_only and party.balance_is_initialized and not party.external_organization_id:
            ledger_balance_by_party[party.id] = safe_money(party.current_balance)
        else:
            ledger_balance_by_party[party.id] = safe_money(party.opening_balance)
            transaction_party_ids.append(party.id)

    if transaction_party_ids:
        debit_expr = Case(
            When(kind="sale", method="credit", then=F("amount")),
            When(kind="purchase_return", method="credit", then=F("amount")),
            When(kind__in={"party_debt", "payment", "outsource_income"}, then=F("amount")),
            default=zero_money,
            output_field=money_field,
        )
        credit_expr = Case(
            When(kind="purchase", method="credit", then=F("amount")),
            When(kind="sale_return", method="credit", then=F("amount")),
            When(kind__in={"receipt", "party_credit", "outsource_payable"}, then=F("amount")),
            default=zero_money,
            output_field=money_field,
        )
        ledger_totals = (
            FinancialTransaction.objects.filter(
                party_id__in=transaction_party_ids,
                invoice__isnull=True,
            )
            .values("party_id")
            .annotate(
                debit=Coalesce(Sum(debit_expr), zero_money),
                credit=Coalesce(Sum(credit_expr), zero_money),
            )
        )
        for row in ledger_totals:
            ledger_balance_by_party[row["party_id"]] += row["debit"] - row["credit"]

    debtors = []
    for customer in customers:
        party = party_by_phone.get(normalize_phone(customer.phone))
        ledger_balance = ledger_balance_by_party.get(party.id, Decimal("0")) if party else Decimal("0")
        debt = max_zero(invoice_debt_by_customer.get(customer.id, Decimal("0")) + ledger_balance)
        if debt > 0:
            debtors.append({"customer": customer, "debt": debt})
    debtors.sort(key=lambda x: x["debt"], reverse=True)
    low_stock = InventoryPart.objects.filter(is_active=True, quantity__lte=models.F("min_stock")).select_related("master_item").order_by("quantity", "master_item__name", "legacy_name")[:30]
    active_warranties = RepairWarranty.objects.filter(status__in=["active", "claimed"], end_date__gte=today).count()
    open_claims = WarrantyClaim.objects.filter(status__in=["open", "accepted"]).count()
    online_leads = OnlineRepairLead.objects.filter(created_at__date__gte=start, created_at__date__lte=end)

    def period_label(value, mode):
        local_value = timezone.localtime(value).date() if hasattr(value, "hour") else value
        jy, jm, _jd = gregorian_to_jalali(local_value.year, local_value.month, local_value.day)
        if mode == "quarterly":
            quarter = ((jm - 1) // 3) + 1
            return (jy, quarter), f"فصل {quarter} {jy}".translate(EN_TO_PERSIAN_DIGITS)
        if mode == "yearly":
            return (jy,), f"سال {jy}".translate(EN_TO_PERSIAN_DIGITS)
        return (jy, jm), f"{jy:04d}/{jm:02d}".translate(EN_TO_PERSIAN_DIGITS)

    def make_period_rows(mode):
        rows = {}

        def row_for(value):
            key, label = period_label(value, mode)
            rows.setdefault(key, {
                "label": label,
                "repair_count": 0,
                "supplier_sales_count": 0,
                "revenue": Decimal("0"),
                "supplier_revenue": Decimal("0"),
                "part_cogs": Decimal("0"),
                "technician_fee": Decimal("0"),
                "extra_cost": Decimal("0"),
                "operating_expense": Decimal("0"),
                "inventory_purchase": Decimal("0"),
                "inventory_out_cost": Decimal("0"),
                "receipts": Decimal("0"),
                "cash_out": Decimal("0"),
            })
            return rows[key]

        for invoice in invoices:
            row = row_for(invoice.repair.created_at)
            amounts = invoice_amounts(invoice, invoice.repair)
            row["revenue"] += max_zero(amounts["total"] - amounts["discount"])
            row["repair_count"] += 1

        for item in issue_costs:
            row = row_for(item.repair.created_at)
            row["part_cogs"] += safe_money(item.part_buy_price)
            row["technician_fee"] += safe_money(item.technician_fee)
            row["extra_cost"] += safe_money(item.extra_cost)

        for tx in transactions:
            row = row_for(tx.transaction_date)
            amount = safe_money(tx.amount)
            is_realized = tx.method in {"cash", "card", "transfer", "gateway"} or (tx.method == "check" and tx.bank_id)
            if tx.kind == "receipt":
                if is_realized:
                    row["receipts"] += amount
            elif tx.kind in {"expense", "petty_out"}:
                row["operating_expense"] += amount
                if is_realized:
                    row["cash_out"] += amount
            elif tx.kind in {"payment", "purchase"}:
                if is_realized:
                    row["cash_out"] += amount
                if tx.kind == "purchase":
                    row["inventory_purchase"] += amount
            elif tx.kind == "sale" and is_realized:
                row["receipts"] += amount
            # petty_in is an internal bank -> petty transfer, not external cash flow.

        movements = InventoryMovement.objects.filter(created_at__date__gte=start, created_at__date__lte=end)
        for movement in movements:
            row = row_for(movement.created_at)
            amount = safe_money(movement.quantity) * safe_money(movement.unit_price)
            if movement.kind == "in":
                row["inventory_purchase"] += amount
            elif movement.kind in {"out", "use"}:
                row["inventory_out_cost"] += amount

        seller = PartSeller.objects.filter(user=request.user, is_active=True).first()
        if seller:
            offers = PartOffer.objects.select_related("part_request").filter(
                seller=seller,
                status__in=["accepted", "waiting_dispatch", "dispatched", "delivered"],
                updated_at__date__gte=start,
                updated_at__date__lte=end,
            )
            for offer in offers:
                row = row_for(offer.updated_at)
                row["supplier_revenue"] += safe_money(offer.total_price)
                row["supplier_sales_count"] += 1

        result = []
        for key in sorted(rows):
            row = rows[key]
            service_cogs = row["part_cogs"] + row["technician_fee"] + row["extra_cost"]
            total_revenue_row = row["revenue"] + row["supplier_revenue"]
            total_cogs = service_cogs + row["inventory_out_cost"]
            gross_profit = total_revenue_row - total_cogs
            operating_profit = gross_profit - row["operating_expense"]
            row.update({
                "total_revenue": total_revenue_row,
                "total_cogs": total_cogs,
                "gross_profit": gross_profit,
                "operating_profit": operating_profit,
                "net_cash_flow": row["receipts"] - row["cash_out"],
                "margin": round((operating_profit / total_revenue_row) * 100) if total_revenue_row > 0 else 0,
            })
            result.append(row)
        return result

    selected_pnl_rows = make_period_rows("monthly")
    report_revenue = sum((row["total_revenue"] for row in selected_pnl_rows), Decimal("0"))
    report_operating_profit = sum((row["operating_profit"] for row in selected_pnl_rows), Decimal("0"))
    professional_reports = {
        "monthly": selected_pnl_rows[-12:],
        "quarterly": make_period_rows("quarterly")[-8:],
        "yearly": make_period_rows("yearly")[-5:],
    }

    six_month_start = end.replace(day=1)
    for _ in range(5):
        six_month_start = (six_month_start - timedelta(days=1)).replace(day=1)
    original_report_sources = (invoices, issue_costs, transactions, start)
    chart_repairs = Repair.objects.filter(created_at__date__gte=six_month_start, created_at__date__lte=end)
    if organization:
        chart_repairs = chart_repairs.filter(organization=organization)
    if status_filter in dict(Repair.STATUS):
        chart_repairs = chart_repairs.filter(status=status_filter)
    if technician_filter:
        chart_repairs = chart_repairs.filter(issue_costs__technician_id=technician_filter).distinct()
    invoices = live_financial_invoices(getattr(organization, "id", None)).select_related("repair").filter(repair__in=chart_repairs)
    issue_costs = RepairIssueCost.objects.filter(repair__in=chart_repairs).select_related("repair")
    transactions = FinancialTransaction.objects.filter(transaction_date__gte=six_month_start, transaction_date__lte=end)
    start = six_month_start
    six_month_profit_rows = make_period_rows("monthly")
    invoices, issue_costs, transactions, start = original_report_sources
    six_month_by_label = {row["label"]: row for row in six_month_profit_rows}
    cursor_month = six_month_start
    while cursor_month <= end:
        _period_key, month_label = period_label(cursor_month, "monthly")
        six_month_by_label.setdefault(month_label, {"label": month_label, "total_revenue": Decimal("0"), "total_cogs": Decimal("0"), "operating_expense": Decimal("0"), "operating_profit": Decimal("0")})
        cursor_month = (cursor_month.replace(day=28) + timedelta(days=4)).replace(day=1)
    six_month_profit_rows = sorted(six_month_by_label.values(), key=lambda row: row["label"])[-6:]
    max_six_month_money = max((max(abs(row["total_revenue"]), abs(row["total_cogs"] + row.get("operating_expense", 0)), abs(row["operating_profit"])) for row in six_month_profit_rows), default=Decimal("1")) or Decimal("1")
    for row in six_month_profit_rows:
        row["total_cost"] = row["total_cogs"] + row.get("operating_expense", Decimal("0"))
        row["revenue_pct"] = max(3, min(100, round(abs(row["total_revenue"]) * 100 / max_six_month_money)))
        row["cost_pct"] = max(3, min(100, round(abs(row["total_cost"]) * 100 / max_six_month_money)))
        row["profit_pct"] = max(3, min(100, round(abs(row["operating_profit"]) * 100 / max_six_month_money)))
        row["is_loss"] = row["operating_profit"] < 0

    # Intake comparisons are scoped to this workshop and current operational filters.
    admission_base = Repair.objects.all()
    if organization:
        admission_base = admission_base.filter(organization=organization)
    if status_filter in dict(Repair.STATUS):
        admission_base = admission_base.filter(status=status_filter)
    if technician_filter:
        admission_base = admission_base.filter(issue_costs__technician_id=technician_filter).distinct()

    current_month = today.replace(day=1)
    month_index = current_month.year * 12 + current_month.month - 1
    first_month_index = month_index - 11
    first_month_year, first_month_zero = divmod(first_month_index, 12)
    query_month_index = first_month_index - 1
    query_month_year, query_month_zero = divmod(query_month_index, 12)
    monthly_start = date(query_month_year, query_month_zero + 1, 1)
    month_counts = admission_base.filter(
        created_at__date__gte=monthly_start, created_at__date__lte=today
    ).annotate(month_bucket=TruncMonth("created_at")).values("month_bucket").annotate(total=Count("id"))
    month_count_map = {(row["month_bucket"].year, row["month_bucket"].month): row["total"] for row in month_counts}
    monthly_admission_rows = []
    max_month_count = 1
    for offset in range(12):
        absolute_month = first_month_index + offset
        year, month_zero = divmod(absolute_month, 12)
        month = month_zero + 1
        previous_year, previous_zero = divmod(absolute_month - 1, 12)
        current_count = month_count_map.get((year, month), 0)
        previous_count = month_count_map.get((previous_year, previous_zero + 1), 0)
        max_month_count = max(max_month_count, current_count, previous_count)
        monthly_admission_rows.append({
            "label": format_jalali_date(date(year, month, 1)),
            "current": current_count, "previous": previous_count,
            "change": round((current_count - previous_count) * 100 / previous_count) if previous_count else None,
        })
    for row in monthly_admission_rows:
        row["current_pct"] = round(row["current"] * 100 / max_month_count)
        row["previous_pct"] = round(row["previous"] * 100 / max_month_count)

    week_start = today - timedelta(days=6)
    previous_week_start = week_start - timedelta(days=7)
    daily_counts = admission_base.filter(
        created_at__date__gte=previous_week_start, created_at__date__lt=week_start + timedelta(days=7)
    ).annotate(day_bucket=TruncDate("created_at")).values("day_bucket").annotate(total=Count("id"))
    daily_count_map = {row["day_bucket"]: row["total"] for row in daily_counts}
    weekly_admission_rows = []
    max_day_count = 1
    for offset in range(7):
        day = week_start + timedelta(days=offset)
        current_count = daily_count_map.get(day, 0)
        previous_count = daily_count_map.get(day - timedelta(days=7), 0)
        max_day_count = max(max_day_count, current_count, previous_count)
        weekly_admission_rows.append({
            "label": format_jalali_date(day), "current": current_count, "previous": previous_count,
            "change": round((current_count - previous_count) * 100 / previous_count) if previous_count else None,
        })
    for row in weekly_admission_rows:
        row["current_pct"] = round(row["current"] * 100 / max_day_count)
        row["previous_pct"] = round(row["previous"] * 100 / max_day_count)

    # daily trend for short ranges; grouped into up to 14 segments for long ranges
    span_days = max((end-start).days + 1, 1)
    bucket_size = max(1, (span_days + 13)//14)
    trend_rows=[]
    cursor=start
    while cursor<=end:
        bucket_end=min(end, cursor+timedelta(days=bucket_size-1))
        bucket_repairs=repairs.filter(created_at__date__gte=cursor, created_at__date__lte=bucket_end)
        bucket_invoices=invoices.filter(repair__created_at__date__gte=cursor, repair__created_at__date__lte=bucket_end)
        bucket_txs=transactions.filter(transaction_date__gte=cursor, transaction_date__lte=bucket_end)
        rev=bucket_invoices.aggregate(total=Sum("total_cost")).get("total") or Decimal("0")
        exp=bucket_txs.filter(kind__in=["payment","expense","petty_out","purchase"]).aggregate(total=Sum("amount")).get("total") or Decimal("0")
        trend_rows.append({"label": format_jalali_date(cursor) if cursor==bucket_end else f"{format_jalali_date(cursor)} تا {format_jalali_date(bucket_end)}", "repairs": bucket_repairs.count(), "success": bucket_repairs.filter(repair_result="success").count(), "online": online_leads.filter(created_at__date__gte=cursor, created_at__date__lte=bucket_end).count(), "revenue": int(rev), "expenses": int(exp), "net": int(rev-exp)})
        cursor=bucket_end+timedelta(days=1)
    max_ops=max([max(r["repairs"],r["success"],r["online"]) for r in trend_rows] or [1])
    max_money=max([max(abs(r["revenue"]),abs(r["expenses"]),abs(r["net"])) for r in trend_rows] or [1])
    for row in trend_rows:
        row["repairs_pct"]=round(row["repairs"]*100/max_ops) if max_ops else 0
        row["success_pct"]=round(row["success"]*100/max_ops) if max_ops else 0
        row["online_pct"]=round(row["online"]*100/max_ops) if max_ops else 0
        row["revenue_pct"]=round(abs(row["revenue"])*100/max_money) if max_money else 0
        row["expense_pct"]=round(abs(row["expenses"])*100/max_money) if max_money else 0
        row["net_pct"]=round(abs(row["net"])*100/max_money) if max_money else 0

    # SVG-ready coordinates keep the analytical view light and responsive without
    # shipping a charting framework to every workshop dashboard.
    point_count = max(len(trend_rows) - 1, 1)
    for index, row in enumerate(trend_rows):
        row["chart_x"] = round(index * 100 / point_count, 2)
        row["repairs_y"] = round(96 - (row["repairs_pct"] * 0.88), 2)
        row["success_y"] = round(96 - (row["success_pct"] * 0.88), 2)
        row["online_y"] = round(96 - (row["online_pct"] * 0.88), 2)
        row["revenue_y"] = round(96 - (row["revenue_pct"] * 0.88), 2)
        row["expense_y"] = round(96 - (row["expense_pct"] * 0.88), 2)
        row["net_y"] = round(96 - (row["net_pct"] * 0.88), 2)
    operations_lines = {
        "repairs": " ".join(f'{row["chart_x"]},{row["repairs_y"]}' for row in trend_rows),
        "success": " ".join(f'{row["chart_x"]},{row["success_y"]}' for row in trend_rows),
        "online": " ".join(f'{row["chart_x"]},{row["online_y"]}' for row in trend_rows),
    }
    financial_lines = {
        "revenue": " ".join(f'{row["chart_x"]},{row["revenue_y"]}' for row in trend_rows),
        "expense": " ".join(f'{row["chart_x"]},{row["expense_y"]}' for row in trend_rows),
        "net": " ".join(f'{row["chart_x"]},{row["net_y"]}' for row in trend_rows),
    }

    insights=[]
    success_count=repairs.filter(repair_result="success").count()
    success_rate=round(success_count*100/repairs.count()) if repairs.count() else 0
    conversion=round(online_leads.filter(status="converted").count()*100/online_leads.count()) if online_leads.count() else 0
    if total_debt>0: insights.append({"tone":"warning","title":"وصول مطالبات","text":f"{money_display(total_debt)} تومان مانده باز در این بازه وجود دارد؛ بدهکاران بزرگ را از بالای جدول پیگیری کن."})
    if success_rate<60 and repairs.count(): insights.append({"tone":"danger","title":"نرخ موفقیت پایین","text":f"نرخ موفقیت {success_rate}٪ است؛ پرونده‌های ناموفق و منتظر قطعه را بررسی کن."})
    else: insights.append({"tone":"success","title":"نرخ موفقیت","text":f"{success_rate}٪ از تعمیرات بازه موفق ثبت شده‌اند."})
    insights.append({"tone":"brand","title":"ورودی اینترنتی","text":f"{online_leads.count()} درخواست آنلاین با نرخ تبدیل {conversion}٪ ثبت شده است."})

    context={
      "filters":{"start":start.isoformat(),"end":end.isoformat(),"start_jalali":format_jalali_date(start),"end_jalali":format_jalali_date(end),"status":status_filter,"technician":technician_filter},
      "cards":{"repairs":repairs.count(),"success":success_count,"success_rate":success_rate,"failed":repairs.filter(repair_result__in=["failed","no_action"]).count(),"revenue":report_revenue,"debt":total_debt,"receipts":total_receipts,"expenses":total_expenses,"net_cash":total_receipts-total_expenses,"net_result":report_operating_profit,"online":online_leads.count(),"online_conversion":conversion,"active_warranties":active_warranties,"open_claims":open_claims},
      "status_rows":status_rows,"technician_rows":technician_rows[:20],"debtors":debtors[:25],"low_stock":low_stock,"trend_rows":trend_rows,"insights":insights,
      "monthly_admission_rows": monthly_admission_rows, "weekly_admission_rows": weekly_admission_rows,
      "operations_lines": operations_lines,
      "financial_lines": financial_lines,
      "model_cost_rows": model_cost_rows[:10],
      "brand_rows": brand_rows,
      "brand_total": brand_total,
      "brand_chart_gradient": brand_chart_gradient,
      "issue_rows": issue_rows,
      "feedback_stats": feedback_stats,
      "professional_reports": professional_reports,
      "six_month_profit_rows": six_month_profit_rows,
      "technician_choices": active_technicians_for_workshop(getattr(request, "organization", None) or panel_organization_for_feature(request.user, request)),
      "status_choices":[("", "همه وضعیت‌ها")]+[(v,status_label(v)) for v,_ in Repair.STATUS],
      "expiring_warranties":RepairWarranty.objects.filter(status__in=["active","claimed"],end_date__gte=today,end_date__lte=today+timedelta(days=14)).select_related("repair","repair__device","repair__device__customer")[:20],
    }
    return render(request,"repairs/reports.html",context)

def reports_export(request):
    start, end = report_date_filters(request)
    organization = panel_organization_for_feature(request.user, request)
    status_filter = (request.GET.get("status") or "").strip()
    technician_filter = only_digits(request.GET.get("technician"))
    repairs = Repair.objects.select_related("device", "device__customer").filter(
        created_at__date__gte=start,
        created_at__date__lte=end,
    )
    if organization:
        repairs = repairs.filter(organization=organization)
    if status_filter in dict(Repair.STATUS):
        repairs = repairs.filter(status=status_filter)
    if technician_filter:
        repairs = repairs.filter(issue_costs__technician_id=technician_filter).distinct()
    repairs = repairs.order_by("-created_at")
    repair_list = list(repairs)
    invoice_map = {
        invoice.repair_id: invoice
        for invoice in Invoice.objects.select_related("repair").filter(repair_id__in=[repair.id for repair in repair_list])
    }
    model_rows = _cost_per_model_rows(repair_list)
    export_format = (request.GET.get("format") or "csv").lower()

    repair_rows = [["شماره قبض", "مشتری", "موبایل", "دستگاه", "وضعیت", "نتیجه", "جمع فاکتور", "مانده", "تاریخ پذیرش"]]
    for repair in repair_list:
        invoice = invoice_map.get(repair.id)
        amounts = invoice_amounts(invoice, repair)
        repair_rows.append([
            repair.code, repair.device.customer.name, repair.device.customer.phone,
            f"{repair.device.brand} {repair.device.model}", status_label(repair.status),
            dict(Repair.RESULT).get(repair.repair_result, repair.repair_result),
            safe_money(invoice.total_cost) if invoice else 0, amounts["payable"], format_jalali_date(repair.created_at),
        ])
    model_export_rows = [["برند", "مدل", "تعداد", "موفق", "نرخ موفقیت", "درآمد", "هزینه مستقیم", "میانگین هزینه", "سود", "حاشیه سود"]]
    model_export_rows.extend([
        [row["brand"], row["model"], row["count"], row["success"], row["success_rate"], row["revenue"], row["total_cost"], row["avg_cost"], row["profit"], row["margin"]]
        for row in model_rows
    ])

    if export_format == "xlsx":
        from billing.views import _write_xlsx_workbook
        summary_rows = [
            ["گزارش مدیریتی تعمیرگاه", "مقدار"],
            ["از تاریخ", format_jalali_date(start)], ["تا تاریخ", format_jalali_date(end)],
            ["تعداد پذیرش", len(repair_list)],
            ["تعمیر موفق", sum(1 for repair in repair_list if repair.repair_result == "success")],
            ["مانده مطالبات", sum((invoice_amounts(invoice, invoice.repair)["payable"] for invoice in invoice_map.values()), Decimal("0"))],
        ]
        content = _write_xlsx_workbook([("خلاصه مدیریتی", summary_rows), ("پذیرش‌ها", repair_rows), ("هزینه مدل گوشی", model_export_rows)])
        response = HttpResponse(content, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        export_stamp = timezone.localtime(timezone.now()).strftime("%Y%m%d-%H%M")
        response["Content-Disposition"] = f'attachment; filename="iranfixit-reports-{export_stamp}.xlsx"'
        return response

    if export_format == "pdf":
        return _reports_pdf_response(start, end, repair_list, model_rows, invoice_map)

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    export_stamp = timezone.localtime(timezone.now()).strftime("%Y%m%d-%H%M")
    response["Content-Disposition"] = f'attachment; filename="iranfixit-reports-{export_stamp}.csv"'
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(["report", "from", start.isoformat(), "to", end.isoformat()])
    writer.writerow([])
    writer.writerow(["receipt_code", "customer", "phone", "device", "status", "result", "invoice_total", "payable", "created_at"])
    for row in repair_rows[1:]:
        writer.writerow(row)
    writer.writerow([])
    writer.writerows(model_export_rows)
    return response

__all__ = ['repair_proforma', 'warranty_management', 'warranty_detail', '_cost_per_model_rows', '_reports_pdf_response', '_draw_rtl', '_ARABIC_FORMS', '_shape_rtl_text', 'reports_dashboard', 'reports_export']
