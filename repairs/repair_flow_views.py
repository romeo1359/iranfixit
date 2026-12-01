"""Repair lifecycle, dashboard, work, and delivery views.

Generated from the former monolithic ``repairs.views`` module.
"""

import re

from .view_support import *
from .repair_services import *
from .parts_views import *
from .people_views import *
from .imei_views import persist_imei_identity_after_acceptance
from saas.analytics.observations import safe_sync_repair_observations
from saas.models import CourierDeliveryMission, Organization, OrganizationMembership, WorkshopOutsourceJob
from saas.services import operational_schema_for_organization, public_schema_context, tenant_schema_context
from billing.models import CashBox, FiscalYear
from billing.services.balances import live_financial_invoices
from billing.services.cashboxes import ensure_active_cashbox
from billing.services.ledger import delete_financial_transactions_safely


def normalize_online_tracking_search_code(value):
    """Canonicalize a public EST-/IFR- tracking code pasted into the panel search."""
    normalized = normalize_digits(value or "").strip().upper()
    match = re.fullmatch(r"(IFR|EST)\s*-?\s*([A-HJ-NP-Z2-9]{12})", normalized)
    return f"{match.group(1)}-{match.group(2)}" if match else ""


def _device_model_image_src(device):
    """Return the shared catalog thumbnail for a device without tenant writes."""
    if not device:
        return ""
    try:
        catalog = PlatformCatalogItem.objects.filter(item_type="device_model", is_active=True)
        canonical_id = getattr(device, "canonical_model_uuid", None)
        with public_schema_context():
            row = catalog.filter(canonical_id=canonical_id).only("image_file", "image_url").first() if canonical_id else None
            if not row:
                names = [value for value in (getattr(device, "marketing_name", ""), getattr(device, "model", ""), getattr(device, "technical_model", "")) if value]
                if names:
                    row = catalog.filter(
                        Q(name__in=names) | Q(factory_model_name__in=names),
                        Q(parent_name__iexact=getattr(device, "brand", "")) | Q(parent__name__iexact=getattr(device, "brand", "")),
                    ).only("image_file", "image_url").first()
        return row.image_src if row else ""
    except Exception:
        return ""


@login_required(login_url="/login/")
def dashboard(request):
    """Manager-grade, role-aware dashboard with lightweight built-in charts.

    The dashboard avoids heavy chart libraries. All chart data is calculated server-side and
    rendered with compact CSS/SVG-like bars, so it stays fast on low-spec workshop PCs.
    """
    if request.user.is_superuser and not request.session.get("support_organization_id"):
        return redirect("saas:dashboard")
    if request.user.is_superuser and getattr(getattr(request, "organization", None), "organization_type", "") == Organization.TYPE_SUPPLIER:
        return redirect("repairs:parts_market")
    caps = panel_capabilities_for_user(request.user)
    role = caps.get("role", "none")
    if role == "seller":
        return redirect("repairs:parts_market")
    organization = panel_organization_for_feature(request.user, request)
    valuation_assignment_count = 0
    if organization:
        with public_schema_context():
            valuation_assignment_count = AuctionValuationAssignment.objects.filter(
                assigned_organization_id=organization.id,
                status="pending",
            ).filter(
                Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())
            ).count()
    today = timezone.localdate()
    period_start = today - timedelta(days=29)
    chart_start = today - timedelta(days=13)

    repair_scope = {"organization_id": organization.id} if organization else {"pk__in": []}
    repairs_qs = Repair.all_objects.filter(**repair_scope).select_related("device", "device__customer")
    invoices_qs = live_financial_invoices(organization.id) if organization else Invoice.all_objects.none()
    invoices_qs = invoices_qs.select_related("repair")
    costs_qs = RepairIssueCost.all_objects.filter(**repair_scope).select_related("repair", "technician")

    def dec(value):
        return value or Decimal("0")

    salary_marker_q = (
        Q(expense_category__title__icontains="حقوق")
        | Q(expense_category__title__icontains="دستمزد")
        | Q(expense_category__title__icontains="پرسنل")
        | Q(description__icontains="حقوق")
        | Q(description__icontains="دستمزد")
        | Q(description__icontains="پرسنل")
    )

    expected_monthly_salary = dec(
        active_technicians_for_workshop(organization)
        .filter(settlement_method__in=["fixed_salary", "mixed"])
        .aggregate(total=Sum("monthly_salary"))
        .get("total")
    )

    def expense_breakdown(start_date, end_date=None):
        date_filter = {"transaction_date__gte": start_date}
        if end_date:
            date_filter["transaction_date__lt"] = end_date
        general_qs = FinancialTransaction.objects.filter(
            kind__in=["expense", "petty_out"], **date_filter
        )
        # پرداختی که صراحتاً حقوق/دستمزد است نیز هزینه عملیاتی محسوب می‌شود.
        payroll_payment_qs = FinancialTransaction.objects.filter(
            kind="payment", **date_filter
        ).filter(salary_marker_q)
        operating = dec(general_qs.aggregate(total=Sum("amount")).get("total")) + dec(
            payroll_payment_qs.aggregate(total=Sum("amount")).get("total")
        )
        registered_payroll = dec(
            FinancialTransaction.objects.filter(
                kind__in=["expense", "petty_out", "payment"], **date_filter
            ).filter(salary_marker_q).aggregate(total=Sum("amount")).get("total")
        )
        # اگر حقوق در اسناد مالی ثبت شده باشد دوباره از پروفایل تکنسین کسر نمی‌شود.
        accrued_salary_gap = max_zero(expected_monthly_salary - registered_payroll)
        return operating, accrued_salary_gap, registered_payroll

    def pct(value, total):
        try:
            value = Decimal(str(value or 0))
            total = Decimal(str(total or 0))
            if total <= 0:
                return 0
            return max(3, min(100, int((value / total) * 100)))
        except Exception:
            return 0

    def safe_count(qs):
        try:
            return qs.count()
        except Exception:
            return 0

    def jalali_label(gdate, with_year=False):
        if jdatetime:
            try:
                jd = jdatetime.date.fromgregorian(date=gdate)
                months = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
                if with_year:
                    return f"{months[jd.month-1]} {str(jd.year).translate(EN_TO_PERSIAN_DIGITS)}"
                return f"{jd.day}".translate(EN_TO_PERSIAN_DIGITS)
            except Exception:
                pass
        if with_year:
            return gdate.strftime("%Y-%m")
        return str(gdate.day).translate(EN_TO_PERSIAN_DIGITS)

    status_keys = ["received", "waiting_coordination", "waiting_part", "checking", "repairing", "outsourced", "done", "delivered", "returned"]
    active_statuses = ["received", "checking", "repairing", "outsourced", "waiting_coordination", "waiting_part"]
    repair_aggregate_fields = {
        "total": Count("id"),
        "open": Count("id", filter=~Q(status__in=["delivered", "returned"])),
        "active": Count("id", filter=Q(status__in=active_statuses)),
        "today": Count("id", filter=Q(created_at__date=today)),
        "yesterday": Count("id", filter=Q(created_at__date=today - timedelta(days=1))),
        "month": Count("id", filter=Q(created_at__date__gte=period_start)),
        "month_success": Count("id", filter=Q(created_at__date__gte=period_start, repair_result="success")),
        "month_delivered": Count("id", filter=Q(created_at__date__gte=period_start, status="delivered")),
    }
    repair_aggregate_fields.update({
        f"status_{key}": Count("id", filter=Q(status=key)) for key in status_keys
    })
    repair_summary = repairs_qs.aggregate(**repair_aggregate_fields)
    status_counts = {key: int(repair_summary.get(f"status_{key}") or 0) for key in status_keys}
    total_repairs = int(repair_summary.get("total") or 0)
    open_count = int(repair_summary.get("open") or 0)
    active_work_count = int(repair_summary.get("active") or 0)
    today_repairs = int(repair_summary.get("today") or 0)
    yesterday_repairs = int(repair_summary.get("yesterday") or 0)
    month_repairs = int(repair_summary.get("month") or 0)
    month_success = int(repair_summary.get("month_success") or 0)
    month_delivered = int(repair_summary.get("month_delivered") or 0)

    sms_queue_count = RepairNotification.objects.filter(channel="sms", delivery_status__in=["queued", "submitted"]).count() if caps.get("sms") else 0
    courier_open_count = CustomerRepairRequest.objects.filter(
        courier_requested=True,
        courier_dispatched_at__isnull=True,
    ).exclude(repair__status="delivered").count() if caps.get("courier") else 0
    courier_paid_waiting_count = CustomerRepairRequest.objects.filter(
        courier_requested=True,
        pickup_fee_payment_status="paid",
        courier_dispatched_at__isnull=True,
    ).exclude(repair__status="delivered").count() if caps.get("courier") else 0

    show_finance = caps.get("finance") or caps.get("reports")
    invoice_total = Decimal("0")
    unpaid_total = Decimal("0")
    today_receipt = Decimal("0")
    today_expense = Decimal("0")
    checks_due_count = 0
    checks_due_amount = Decimal("0")
    month_revenue = Decimal("0")
    month_direct_cost = Decimal("0")
    month_operating_expense = Decimal("0")
    month_fixed_salary = Decimal("0")
    month_gross_profit = Decimal("0")
    month_profit = Decimal("0")
    profit_margin = 0

    if show_finance:
        invoice_total = dec(invoices_qs.aggregate(total=Sum("total_cost")).get("total"))
        unpaid_total = (
            invoices_qs.filter(is_paid=False)
            .aggregate(total=Sum(models.F("total_cost") - models.F("discount_amount") - models.F("deposit_amount") - models.F("paid_amount")))
            .get("total")
            or Decimal("0")
        )
        unpaid_total = max_zero(unpaid_total)
        realized_filter = Q(method__in=["cash", "card", "transfer", "gateway"]) | Q(method="check", bank__isnull=False)
        today_receipt = dec(FinancialTransaction.objects.filter(realized_filter, kind="receipt", transaction_date=today).aggregate(total=Sum("amount")).get("total"))
        today_expense = dec(FinancialTransaction.objects.filter(realized_filter, kind__in=["payment", "expense", "petty_out"], transaction_date=today).aggregate(total=Sum("amount")).get("total"))
        checks_due = Check.objects.exclude(status="cashed")
        checks_due_count = checks_due.count()
        checks_due_amount = dec(checks_due.aggregate(total=Sum("amount")).get("total"))

        month_invoice = invoices_qs.filter(repair__created_at__date__gte=period_start).aggregate(total=Sum("total_cost"), discount=Sum("discount_amount"))
        month_revenue = dec(month_invoice.get("total")) - dec(month_invoice.get("discount"))
        month_costs = costs_qs.filter(repair__created_at__date__gte=period_start).aggregate(
            part=Sum("part_buy_price"), tech=Sum("technician_fee"), extra=Sum("extra_cost")
        )
        month_direct_cost = dec(month_costs.get("part")) + dec(month_costs.get("tech")) + dec(month_costs.get("extra"))
        month_operating_expense, month_fixed_salary, month_registered_salary = expense_breakdown(period_start)
        month_gross_profit = month_revenue - month_direct_cost
        month_profit = month_gross_profit - month_operating_expense - month_fixed_salary
        profit_margin = int((month_profit / month_revenue) * 100) if month_revenue > 0 else 0

    # Online / internet intake metrics
    # Share one bounded three-day window with the marketplace dashboard
    # below. Initialize it before the workshop follow-up queue uses it.
    now = timezone.now()
    active_window = Q(published_at__gte=now - timedelta(days=3)) | Q(
        published_at__isnull=True, created_at__gte=now - timedelta(days=3)
    )
    not_future = Q(published_at__isnull=True) | Q(published_at__lte=now)
    online_month_qs = OnlineRepairLead.objects.filter(created_at__date__gte=period_start)
    online_today = OnlineRepairLead.objects.filter(created_at__date=today).count()
    online_month = online_month_qs.count()
    online_converted_month = online_month_qs.filter(status="converted").count()
    # The dashboard is an operational queue, not a historical report: never
    # surface online inquiries older than the three-day active window.
    unverified_online_leads_qs = OnlineRepairLead.objects.filter(
        status="otp_sent", secretary_followup_required=True
    ).filter(active_window, not_future).order_by("-updated_at")
    unverified_online_leads_count = unverified_online_leads_qs.count() if caps.get("repairs") else 0
    unverified_online_leads = unverified_online_leads_qs[:4] if caps.get("repairs") else []
    online_conversion_rate = int((online_converted_month / online_month) * 100) if online_month else 0

    # Marketplace requests are stored in the shared operational schema, rather
    # than necessarily in the workshop's tenant schema. Count only requests
    # that can still receive a quote so the dashboard CTA matches its target.
    online_market_active_count = 0
    if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.vendor == "postgresql":
        with public_schema_context():
            market_default_org = Organization.objects.filter(is_default=True).only("id", "schema_name").first()
        if market_default_org:
            from saas.services import operational_schema_for_organization

            market_schema = operational_schema_for_organization(market_default_org) or market_default_org.schema_name
            if market_schema:
                with tenant_schema_context(market_schema):
                    online_market_active_count = OnlineRepairLead.all_objects.filter(
                        status__in=["proposal_open", "priced", "customer_notified"],
                    ).filter(active_window, not_future).count()
                    online_market_active_count += OnlineRepairConnection.all_objects.filter(
                        workshop_id=organization.id,
                        status="active",
                        lead__status="matched",
                    ).filter(
                        Q(lead__published_at__gte=now - timedelta(days=3))
                        | Q(lead__published_at__isnull=True, lead__created_at__gte=now - timedelta(days=3)),
                        Q(lead__published_at__isnull=True) | Q(lead__published_at__lte=now),
                    ).count()
    else:
        online_market_active_count = OnlineRepairLead.all_objects.filter(
            status__in=["proposal_open", "priced", "customer_notified"],
        ).filter(active_window, not_future).count()
        if organization:
            online_market_active_count += OnlineRepairConnection.all_objects.filter(
                workshop_id=organization.id,
                status="active",
                lead__status="matched",
            ).filter(
                Q(lead__published_at__gte=now - timedelta(days=3))
                | Q(lead__published_at__isnull=True, lead__created_at__gte=now - timedelta(days=3)),
                Q(lead__published_at__isnull=True) | Q(lead__published_at__lte=now),
            ).count()

    # Status chart
    status_labels = {
        "received": "پذیرش",
        "waiting_coordination": "هماهنگی",
        "waiting_part": "قطعه",
        "checking": "بررسی",
        "repairing": "تعمیر",
        "outsourced": "واسپاری",
        "done": "آماده تحویل",
        "delivered": "تحویل شده",
        "returned": "مرجوعی",
    }
    max_status = max(status_counts.values()) if status_counts else 0
    status_chart = [
        {"label": status_labels[k], "count": status_counts[k], "pct": pct(status_counts[k], max_status)}
        for k in status_keys
        if status_counts[k] or k in ["received", "repairing", "outsourced", "done", "delivered"]
    ]

    # Daily operational chart, last 14 days
    daily_chart = []
    max_daily = 1
    repair_daily = {
        row["created_at__date"]: row
        for row in repairs_qs.filter(created_at__date__gte=chart_start)
        .values("created_at__date")
        .annotate(
            received=Count("id"),
            success=Count("id", filter=Q(repair_result="success")),
        )
    }
    online_daily = {
        row["created_at__date"]: int(row["total"] or 0)
        for row in OnlineRepairLead.objects.filter(created_at__date__gte=chart_start)
        .values("created_at__date")
        .annotate(total=Count("id"))
    }
    receipt_daily = {
        row["transaction_date"]: row["total"] or Decimal("0")
        for row in FinancialTransaction.objects.filter(kind="receipt", transaction_date__gte=chart_start, transaction_date__lte=today)
        .values("transaction_date").annotate(total=Sum("amount"))
    }
    raw_daily = []
    for i in range(14):
        day = chart_start + timedelta(days=i)
        repair_row = repair_daily.get(day, {})
        received = int(repair_row.get("received") or 0)
        success = int(repair_row.get("success") or 0)
        online = online_daily.get(day, 0)
        max_daily = max(max_daily, received, success, online)
        raw_daily.append({"date": day, "received": received, "success": success, "online": online})
    for row in raw_daily:
        daily_chart.append({
            "label": jalali_label(row["date"]),
            "received": row["received"],
            "success": row["success"],
            "online": row["online"],
            "received_pct": pct(row["received"], max_daily),
            "success_pct": pct(row["success"], max_daily),
            "online_pct": pct(row["online"], max_daily),
        })
    daily_line_points = {"received": [], "success": [], "online": []}
    for index, row in enumerate(raw_daily):
        x = round((index * 100) / max(len(raw_daily) - 1, 1), 2)
        for key in daily_line_points:
            value = Decimal(str(row[key] or 0))
            y = round(float(94 - ((value / Decimal(max_daily)) * Decimal(84))), 2) if max_daily else 94
            daily_line_points[key].append(f"{x},{y}")
    daily_line_points = {key: " ".join(points) for key, points in daily_line_points.items()}
    for index, row in enumerate(daily_chart):
        row["chart_x"] = round((index * 100) / max(len(daily_chart) - 1, 1), 2)
        row["received_y"] = round(float(94 - ((Decimal(str(row["received"] or 0)) / Decimal(max_daily)) * Decimal(84))), 2) if max_daily else 94
        row["success_y"] = round(float(94 - ((Decimal(str(row["success"] or 0)) / Decimal(max_daily)) * Decimal(84))), 2) if max_daily else 94
        row["online_y"] = round(float(94 - ((Decimal(str(row["online"] or 0)) / Decimal(max_daily)) * Decimal(84))), 2) if max_daily else 94

    # Daily profit/loss trend for the current week (last 7 days).
    weekday_names = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]
    daily_expense_totals = {
        row["transaction_date"]: row["total"] or Decimal("0")
        for row in FinancialTransaction.objects.filter(kind__in=["expense", "petty_out"], transaction_date__gte=today - timedelta(days=6), transaction_date__lte=today)
        .values("transaction_date").annotate(total=Sum("amount"))
    }
    daily_payroll_totals = {
        row["transaction_date"]: row["total"] or Decimal("0")
        for row in FinancialTransaction.objects.filter(kind="payment", transaction_date__gte=today - timedelta(days=6), transaction_date__lte=today)
        .filter(salary_marker_q).values("transaction_date").annotate(total=Sum("amount"))
    }
    raw_profit_rows = []
    max_money = Decimal("1")
    for offset in range(-6, 1):
        report_day = today + timedelta(days=offset)
        inv = invoices_qs.filter(repair__created_at__date=report_day).aggregate(total=Sum("total_cost"), discount=Sum("discount_amount"))
        revenue = dec(inv.get("total")) - dec(inv.get("discount"))
        cost = costs_qs.filter(repair__created_at__date=report_day).aggregate(part=Sum("part_buy_price"), tech=Sum("technician_fee"), extra=Sum("extra_cost"))
        direct_cost = dec(cost.get("part")) + dec(cost.get("tech")) + dec(cost.get("extra"))
        # Use only amounts posted on the day; never charge a whole monthly salary for each day.
        operating_expense = daily_expense_totals.get(report_day, Decimal("0")) + daily_payroll_totals.get(report_day, Decimal("0"))
        total_cost = direct_cost + operating_expense
        profit = revenue - total_cost
        max_money = max(max_money, abs(revenue), abs(total_cost), abs(profit))
        raw_profit_rows.append({"date": report_day, "revenue": revenue, "cost": total_cost, "profit": profit})
    profit_chart = []
    for row in raw_profit_rows:
        profit_chart.append({
            "label": weekday_names[row["date"].weekday()], "date_label": jalali_label(row["date"]),
            "revenue": row["revenue"], "cost": row["cost"], "profit": row["profit"],
            "revenue_display": money_display(row["revenue"]), "cost_display": money_display(row["cost"]),
            "profit_display": money_display(row["profit"]), "revenue_pct": pct(row["revenue"], max_money),
            "cost_pct": pct(row["cost"], max_money), "profit_pct": pct(abs(row["profit"]), max_money),
            "is_loss": row["profit"] < 0,
        })

    # Technician / employee performance chart
    technician_rows = []
    if caps.get("technicians") or caps.get("reports") or role in ["admin", "manager"]:
        qs = (
            RepairIssueCost.objects.filter(technician__isnull=False, repair__created_at__date__gte=period_start)
            .values("technician_id", "technician__name")
            .annotate(
                issue_count=Count("id"),
                repair_count=Count("repair", distinct=True),
                success_count=Count("repair", filter=Q(repair__repair_result="success"), distinct=True),
                fee_total=Sum("technician_fee"),
            )
            .order_by("-success_count", "-repair_count", "technician__name")[:8]
        )
        max_tech = 1
        raw_tech = []
        for item in qs:
            score = int(item.get("success_count") or 0) * 2 + int(item.get("repair_count") or 0)
            max_tech = max(max_tech, score)
            raw_tech.append((item, score))
        for item, score in raw_tech:
            technician_rows.append({
                "name": item.get("technician__name") or "بدون نام",
                "repair_count": item.get("repair_count") or 0,
                "success_count": item.get("success_count") or 0,
                "issue_count": item.get("issue_count") or 0,
                "fee_display": money_display(item.get("fee_total") or Decimal("0")),
                "pct": pct(score, max_tech),
            })

    priority_cards = []
    if caps.get("repairs"):
        priority_cards.extend([
            {
                "key": "reception_summary",
                "title": "کل ورودی",
                "value": repairs_qs.count(),
                "hint": "تمام پذیرش‌های این تعمیرگاه",
                "href": reverse("repairs:list") + "?status=all",
                "icon": "archive",
                "tone": "brand",
                "is_reception_summary": True,
                "today": today_repairs,
                "yesterday": yesterday_repairs,
                "period_30": month_repairs,
            },
            {"key": "success", "title": "تعمیر موفق", "value": month_success, "hint": "۳۰ روز اخیر", "href": reverse("repairs:list") + "?result=success", "icon": "badge-check", "tone": "success"},
            {"key": "online", "title": "استعلام آنلاین", "value": online_market_active_count, "hint": "قیمت‌دهی فعال و انتخاب مشتری", "href": reverse("repairs:online_requests"), "icon": "globe-2", "tone": "brand"},
        ])
    if show_finance:
        priority_cards.insert(0, {"key": "profit", "title": "سود خالص ثبت‌شده", "value": money_display(month_profit), "hint": f"حاشیه {profit_margin}%", "href": reverse("repairs:reports"), "icon": "trending-up", "tone": "success" if month_profit >= 0 else "danger", "is_money": True})
        priority_cards.append({"key": "debt", "title": "مانده وصول", "value": money_display(unpaid_total), "hint": "ریسک نقدینگی", "href": reverse("repairs:customer_debtors"), "icon": "circle-dollar-sign", "tone": "warning", "is_money": True})
    if caps.get("courier") and courier_paid_waiting_count:
        priority_cards.append({
            "key": "courier_paid",
            "title": "درخواست پرداخت‌شده پیک",
            "value": courier_paid_waiting_count,
            "hint": "آماده اعزام پیک",
            "href": reverse("repairs:online_requests") + "?status=paid_fee",
            "icon": "bike",
            "tone": "danger" if courier_paid_waiting_count else "success",
        })

    focus_actions = []
    if show_finance and month_profit < 0:
        focus_actions.append({"title": "سود ماه منفی است", "text": "هزینه مستقیم تعمیرها از مبلغ فاکتور بیشتر شده؛ قیمت‌گذاری و اجرت‌ها را بررسی کن.", "href": reverse("repairs:reports"), "cta": "گزارش کامل", "tone": "danger"})
    if caps.get("repairs") and status_counts["done"]:
        focus_actions.append({"title": "تحویل‌های آماده را ببند", "text": "دستگاه آماده تحویل اگر امروز بسته شود سریع‌تر به دریافت نقدی تبدیل می‌شود.", "href": reverse("repairs:list") + "?status=done", "cta": "مشاهده آماده تحویل", "tone": "success"})
    if caps.get("repairs") and unverified_online_leads_count:
        focus_actions.append({"title": "استعلام‌های آنلاین منتظر قیمت‌دهی هستند", "text": "برای این درخواست‌های فعال قیمت و زمان تعمیر ثبت کنید.", "href": reverse("repairs:online_requests") + "?status=repair_market", "cta": "قیمت‌دهی آنلاین", "tone": "brand"})
    if caps.get("repairs") and status_counts["waiting_coordination"]:
        focus_actions.append({"title": "هماهنگی‌های معطل را تماس بگیر", "text": "این پرونده‌ها معمولاً با یک تماس کوتاه از توقف خارج می‌شوند.", "href": reverse("repairs:list") + "?status=waiting_coordination", "cta": "پیگیری هماهنگی", "tone": "warning"})
    if show_finance and unpaid_total > 0:
        focus_actions.append({"title": "وصولی‌های باز را کم کن", "text": "بدهکاران را از بالاترین مانده بررسی کن و پیامک/تماس بزن.", "href": reverse("repairs:customer_debtors"), "cta": "لیست بدهکاران", "tone": "danger"})

    part_offer_alerts = []
    if caps.get("parts_market") or caps.get("repairs"):
        for part_request in (
            PartRequest.objects.filter(status="quoted", offers__status="pending")
            .select_related("repair", "repair__device", "selected_offer", "selected_offer__seller")
            .prefetch_related(
            Prefetch("offers", queryset=PartOffer.all_objects.select_related("seller"))
        )
            .distinct()
            .order_by("-updated_at")[:5]
        ):
            part_offer_alerts.append(_decorate_part_request_for_market(part_request))
    if part_offer_alerts:
        total_offers = sum(getattr(item, "available_count", 0) for item in part_offer_alerts)
        focus_actions.insert(0, {"title": "پیشنهاد قطعه جدید دارید", "text": f"{total_offers} تأمین‌کننده برای قطعات منتظر قیمت یا موجودی اعلام کرده‌اند.", "href": reverse("repairs:parts_market"), "cta": "بررسی پیشنهادها", "tone": "warning"})
    if not focus_actions:
        focus_actions.append({"title": "وضعیت امروز آرام است", "text": "شاخص بحرانی ندارید؛ پذیرش‌های جدید و گزارش روزانه را مرور کنید.", "href": reverse("repairs:list") if caps.get("repairs") else "/panel/", "cta": "ادامه کار", "tone": "success"})

    missing_dashboard_modules = []
    module_suggestions = [
        ("finance", "مدیریت مالی", "بدهی، طلب، چک‌ها، دریافت‌ها و سود را در داشبورد فعال می‌کند."),
        ("reports", "گزارشات حرفه‌ای", "تحلیل عملکرد تعمیرکاران، روند پذیرش و شاخص‌های مدیریتی را اضافه می‌کند."),
        ("sms", "سیستم پیامک", "اطلاع‌رسانی خودکار وضعیت تعمیر، بدهی و تحویل را فعال می‌کند."),
        ("courier", "درخواست پیک", "درخواست دریافت و تحویل دستگاه را به داشبورد عملیاتی اضافه می‌کند."),
        ("inventory", "انبار و قطعات", "هشدار کمبود قطعه و گردش موجودی را هوشمند می‌کند."),
        ("parts_market", "قطعات آنلاین", "درخواست قطعه و پیشنهاد تأمین‌کننده‌ها را به جریان تعمیر وصل می‌کند."),
    ]
    for capability, title, text in module_suggestions:
        if not caps.get(capability):
            missing_dashboard_modules.append({"title": title, "text": text})
    missing_dashboard_modules = missing_dashboard_modules[:3]

    ready_repairs = []
    if caps.get("repairs"):
        for repair in repairs_qs.filter(status="done").order_by("-created_at")[:5]:
            try:
                invoice = repair.invoice
            except Invoice.DoesNotExist:
                invoice = None
            ready_repairs.append({"repair": repair, "family": customer_family_name(repair.device.customer), "payable": money_display(invoice_amounts(invoice, repair)["payable"]) if show_finance else ""})

    recent_repairs = []
    if caps.get("repairs"):
        for repair in repairs_qs.order_by("-created_at")[:5]:
            repair.customer_family = customer_family_name(repair.device.customer)
            try:
                repair.invoice_info = repair.invoice
            except Invoice.DoesNotExist:
                repair.invoice_info = None
            repair.payable_display = money_display(invoice_amounts(repair.invoice_info, repair)["payable"]) if show_finance else "—"
            recent_repairs.append(repair)

    with public_schema_context():
        news_rows = list(
            PlatformNewsItem.objects.filter(is_active=True, published_at__lte=timezone.now())
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
            .order_by("-is_pinned", "-published_at", "-id")
            .values("id", "title", "summary", "source_name", "source_url", "published_at", "is_pinned")[:10]
        )
    for item in news_rows:
        item["icon"] = "newspaper"
        item["source_name"] = (
            f"{item.get('source_name') or 'اخبار ایران فیکسیت'} · "
            f"{format_jalali_date(timezone.localtime(item['published_at']))}"
        )
    if not news_rows and show_finance:
        news_rows = [
            {"title": f"چک در راه: {row.number}", "summary": f"سررسید {row.due_date} | مبلغ {money_display(row.amount)} تومان | {row.owner_name or 'بدون نام صادرکننده'}", "source_name": "یادآور حسابداری", "source_url": reverse("billing:check"), "is_pinned": False, "icon": "calendar-clock"}
            for row in Check.objects.exclude(status__in=["cashed", "returned_to_owner"]).order_by("due_date")[:6]
        ]
    if not news_rows:
        slogans = [
            ("هر پذیرش دقیق، یک مشتری آسوده‌تر", "ثبت روشن جزئیات امروز، پیگیری فردا را ساده می‌کند."),
            ("کیفیت از جزئیات شروع می‌شود", "یک بررسی کوتاه پیش از تحویل، اعتماد بلندمدت می‌سازد."),
            ("کارهای مهم را آرام و کامل پیش ببرید", "اولویت‌های امروز را یکی‌یکی ببندید و نتیجه را ثبت کنید."),
        ]
        title, summary = slogans[today.toordinal() % len(slogans)]
        news_rows = [{"title": title, "summary": summary, "source_name": f"تقویم امروز · {format_jalali_date(today)}", "source_url": "", "is_pinned": False, "icon": "sparkles"}]

    setup_tasks = []
    workshop_location_incomplete = False
    if organization and organization.owner_id == request.user.id:
        workshop_profile = WorkshopProfile.for_organization(organization)
        if workshop_profile:
            effective_province = (workshop_profile.province or organization.province or "").strip()
            effective_city = (workshop_profile.city or organization.city or "").strip()
            effective_address = (workshop_profile.address or workshop_profile.address_from_map or organization.address or "").strip()
            effective_lat = workshop_profile.map_lat if workshop_profile.map_lat is not None else organization.latitude
            effective_lng = workshop_profile.map_lng if workshop_profile.map_lng is not None else organization.longitude
        else:
            effective_province = (organization.province or "").strip()
            effective_city = (organization.city or "").strip()
            effective_address = (organization.address or "").strip()
            effective_lat = organization.latitude
            effective_lng = organization.longitude
        workshop_location_incomplete = not all([effective_province, effective_city, effective_address, effective_lat is not None, effective_lng is not None])
        if workshop_location_incomplete:
            setup_tasks.append({"title": "تکمیل موقعیت تعمیرگاه", "text": "استان، شهر، نشانی و نقطه نقشه را یک‌بار ثبت کنید.", "href": reverse("repairs:workshop") + "#workshopLocation", "icon": "map-pin-plus"})
        if show_finance and not FiscalYear.all_objects.filter(organization_id=organization.id, status="open").exists():
            setup_tasks.append({"title": "تعیین سال مالی", "text": "سال مالی جاری را یک‌بار ایجاد کنید تا گزارش‌های مالی روی بازه صحیح قرار بگیرند.", "href": reverse("billing:fiscal_years"), "icon": "calendar-range"})

    return render(
        request,
        "dashboard.html",
        {
            "panel_perms": caps,
            "dashboard_role": role,
            "dashboard_role_label": caps.get("role_label", ""),
            "show_finance": show_finance,
            "total": total_repairs if caps.get("repairs") else 0,
            "open_count": open_count,
            "in_progress": active_work_count,
            "done": status_counts["done"],
            "today_repairs": today_repairs,
            "month_repairs": month_repairs,
            "month_success": month_success,
            "month_delivered": month_delivered,
            "status_counts": status_counts,
            "status_chart": status_chart,
            "daily_chart": daily_chart,
            "daily_line_points": daily_line_points,
            "profit_chart": profit_chart,
            "technician_rows": technician_rows,
            "priority_cards": priority_cards[:7],
            "mobile_priority_cards": priority_cards[:4],
            "focus_actions": focus_actions[:5],
            "primary_focus": focus_actions[0],
            "notification_count": sms_queue_count,
            "invoice_total_display": money_display(invoice_total),
            "unpaid_total_display": money_display(unpaid_total),
            "today_receipt_display": money_display(today_receipt),
            "today_expense_display": money_display(today_expense),
            "checks_due_count": checks_due_count,
            "checks_due_amount_display": money_display(checks_due_amount),
            "month_revenue_display": money_display(month_revenue),
            "month_direct_cost_display": money_display(month_direct_cost),
            "month_operating_expense_display": money_display(month_operating_expense),
            "month_fixed_salary_display": money_display(month_fixed_salary),
            "month_overhead_cost_display": money_display(month_operating_expense + month_fixed_salary),
            "month_gross_profit_display": money_display(month_gross_profit),
            "month_profit_display": money_display(month_profit),
            "profit_margin": profit_margin,
            "online_today": online_today,
            "online_month": online_month,
            "online_converted_month": online_converted_month,
            "online_conversion_rate": online_conversion_rate,
            "courier_requests_count": courier_open_count,
            "courier_paid_waiting_count": courier_paid_waiting_count,
            "unverified_online_leads": unverified_online_leads,
            "unverified_online_leads_count": unverified_online_leads_count,
            "recent_repairs": recent_repairs,
            "ready_repairs": ready_repairs,
            "part_offer_alerts": part_offer_alerts,
            "missing_dashboard_modules": missing_dashboard_modules,
            "dashboard_news": news_rows,
            "valuation_assignment_count": valuation_assignment_count,
            "workshop_location_incomplete": workshop_location_incomplete,
            "setup_tasks": setup_tasks,
        },
    )

def repair_list(request):
    sort_key = (request.GET.get("sort") or "updated").strip()
    sort_options = {
        "updated": "-updated_at",
        "newest": "-created_at",
        "oldest": "created_at",
        "receipt": "-code",
        "customer": "device__customer__name",
        "status": "status",
    }
    repairs = (
        Repair.objects
        .select_related("device", "device__customer", "invoice", "customer_request")
        .order_by(sort_options.get(sort_key, "-updated_at"), "-id")
    )
    # Default to the complete tenant history. After the Legacy migration many
    # workshops mostly contain delivered/returned records; opening the page on
    # only `repairing` made a healthy workspace look empty.
    status_filter = (request.GET.get("status") or "all").strip()
    if status_filter == "all":
        status_filter = ""
    query = (request.GET.get("q") or "").strip()
    online_tracking_repair_id = None
    online_tracking_lead_id = None
    model_filter = (request.GET.get("model") or "").strip()
    imei_filter = only_digits(request.GET.get("imei"))
    phone_filter = normalize_phone(request.GET.get("phone"))
    family_filter = (request.GET.get("family") or "").strip()
    if status_filter == "repairing":
        repairs = repairs.filter(status__in=["repairing", "outsourced", "returned"])
    elif status_filter:
        repairs = repairs.filter(status=status_filter)
    if query:
        query_digits = only_digits(query)
        normalized_query = normalize_digits(query).strip()
        search_filter = (
            models.Q(code__icontains=query)
            | models.Q(code__icontains=normalized_query)
            | models.Q(device__imei__icontains=query)
            | models.Q(device__imei__icontains=query_digits)
            | models.Q(device__serial_number__icontains=query)
            | models.Q(device__model__icontains=query)
            | models.Q(device__marketing_name__icontains=query)
            | models.Q(device__customer__name__icontains=query)
            | models.Q(device__customer__phone__icontains=query)
            | models.Q(device__customer__phone__icontains=query_digits)
        )
        # Public online-request tracking codes (EST-/IFR-) are stored with a
        # prefix and separator, while users often paste the compact SMS form.
        # Resolve only within this workshop and add its converted repair to the
        # already tenant-scoped queryset; never search across workshops.
        tracking_code = normalize_online_tracking_search_code(query)
        organization_id = getattr(getattr(request, "organization", None), "id", None)
        if tracking_code and organization_id:
            try:
                with public_schema_context():
                    default_org = Organization.objects.filter(is_default=True).only("id", "schema_name").first()
                tracking_schema = (
                    operational_schema_for_organization(default_org) or default_org.schema_name
                    if default_org else ""
                )
                if tracking_schema:
                    with tenant_schema_context(tracking_schema):
                        visible_tracking_leads = OnlineRepairLead.all_objects.filter(
                                tracking_code__iexact=tracking_code,
                            ).filter(
                                models.Q(
                                    status__in=["proposal_open", "priced", "customer_notified"],
                                    published_at__gt=timezone.now() - timedelta(days=3),
                                    published_at__lte=timezone.now(),
                                )
                                | models.Q(
                                    status="matched",
                                    connections__workshop_id=organization_id,
                                    connections__status="active",
                                )
                            )
                        visible_tracking_lead = visible_tracking_leads.values(
                            "id", "created_repair_id"
                        ).first()
                        if visible_tracking_lead:
                            online_tracking_lead_id = visible_tracking_lead["id"]
                            online_tracking_repair_id = visible_tracking_lead["created_repair_id"]
            except Exception:
                logger.exception(
                    "Could not resolve online tracking code in repair search",
                    extra={"organization_id": organization_id},
                )
        if online_tracking_repair_id:
            search_filter |= models.Q(pk=online_tracking_repair_id)
        elif online_tracking_lead_id:
            return redirect(
                f"{reverse('repairs:online_requests')}?"
                f"{urlencode({'tracking_code': normalize_online_tracking_search_code(query)})}"
            )
        repairs = repairs.filter(search_filter)
    if model_filter:
        repairs = repairs.filter(device__model__icontains=model_filter)
    if imei_filter:
        repairs = repairs.filter(models.Q(device__imei__icontains=imei_filter) | models.Q(device__serial_number__icontains=imei_filter))
    if phone_filter:
        repairs = repairs.filter(device__customer__phone__icontains=phone_filter)
    if family_filter:
        repairs = repairs.filter(device__customer__name__icontains=family_filter)

    # Decorate only the visible page. The old implementation materialized the
    # complete tenant history and then ran per-repair work, which became very
    # slow after the Legacy import.
    counts = repairs.order_by()
    paginator = Paginator(repairs, 30)
    page_obj = paginator.get_page(request.GET.get("page"))
    repairs = list(page_obj.object_list)
    visible_repair_ids = [r.id for r in repairs]
    online_repair_ids = set(OnlineRepairLead.objects.filter(created_repair_id__in=visible_repair_ids).values_list("created_repair_id", flat=True)) if repairs else set()
    technician_ready_rows = {}
    courier_mission_map = {}
    outsource_job_map = {}
    target_outsource_job_map = {}
    if visible_repair_ids:
        organization_id = getattr(getattr(request, "organization", None), "id", None)
        if organization_id:
            try:
                with public_schema_context():
                    courier_mission_map = {
                        row.repair_id: row
                        for row in CourierDeliveryMission.objects.select_related("assigned_courier").filter(
                            workshop_id=organization_id, repair_id__in=visible_repair_ids
                        )
                    }
                    outsource_job_map = {
                        row.source_repair_id: row
                        for row in WorkshopOutsourceJob.objects.select_related("target_organization").filter(
                            source_organization_id=organization_id,
                            source_repair_id__in=visible_repair_ids,
                        ).exclude(status="cancelled")
                    }
                    target_outsource_job_map = {
                        row.target_repair_id: row
                        for row in WorkshopOutsourceJob.objects.select_related("source_organization").filter(
                            target_organization_id=organization_id, target_repair_id__in=visible_repair_ids
                        ).exclude(status="cancelled")
                    }
            except Exception:
                logger.exception("Could not decorate repair list with public workflow missions")
        for row in (
            RepairIssueCost.objects.filter(repair_id__in=visible_repair_ids, technician_proposed_status="done")
            .select_related("technician")
            .order_by("repair_id", "-technician_proposed_at", "-id")
        ):
            technician_ready_rows.setdefault(row.repair_id, row)
    for repair in repairs:
        repair.is_online_acceptance = repair.id in online_repair_ids or "منبع پذیرش: پذیرش آنلاین" in (repair.problem or "")
        first_issue = "-"
        for line in repair.problem.splitlines():
            if line.startswith("عیب اعلام شده:"):
                first_issue = line.split(":", 1)[-1].split("،", 1)[0].strip() or "-"
                break
        if first_issue == "-" and repair.problem:
            first_issue = repair.problem.splitlines()[0][:80]
        repair.first_issue = first_issue
        repair.customer_family = customer_family_name(repair.device.customer)
        try:
            repair.invoice_info = repair.invoice
        except Invoice.DoesNotExist:
            repair.invoice_info = None
        amounts = invoice_amounts(repair.invoice_info, repair)
        repair.payable_amount = amounts["payable"]
        repair.has_payable_amount = repair.payable_amount > 0
        repair.payable_amount_display = money_display(repair.payable_amount)
        try:
            repair.customer_request_info = repair.customer_request
        except CustomerRepairRequest.DoesNotExist:
            repair.customer_request_info = None
        repair.courier_mission_info = courier_mission_map.get(repair.id)
        repair.outsource_job_info = outsource_job_map.get(repair.id)
        repair.outsource_target_job_info = target_outsource_job_map.get(repair.id)
        repair.can_return = False
        repair.return_deadline_display = ""
        repair.technician_ready_item = technician_ready_rows.get(repair.id)
        repair.waiting_part_summary = None
        if repair.status == "waiting_part":
            latest_request = repair.part_requests.prefetch_related("offers", "offers__seller").order_by("-created_at").first()
            if latest_request:
                repair.waiting_part_summary = _decorate_part_request_for_market(latest_request)
        if repair.status == "delivered":
            workshop = WorkshopProfile.current()
            delivered_at = repair.delivered_at or repair.created_at
            deadline = delivered_at + timedelta(days=int(workshop.return_grace_days or 0))
            repair.can_return = timezone.now() <= deadline
            repair.return_deadline_display = format_jalali_date(timezone.localtime(deadline)) if deadline else ""

    incoming_outsource_jobs = []
    incoming_outsource_count = 0
    organization_id = getattr(getattr(request, "organization", None), "id", None)
    if status_filter == "repairing" and organization_id and not phone_filter and not family_filter:
        try:
            with public_schema_context():
                incoming_jobs = WorkshopOutsourceJob.objects.filter(
                    target_organization_id=organization_id,
                    status="working",
                )
                if query:
                    incoming_jobs = incoming_jobs.filter(
                        Q(source_repair_code__icontains=query)
                        | Q(device_brand__icontains=query)
                        | Q(device_model__icontains=query)
                    )
                if model_filter:
                    incoming_jobs = incoming_jobs.filter(device_model__icontains=model_filter)
                if imei_filter:
                    incoming_jobs = incoming_jobs.filter(device_imei__icontains=imei_filter)
                incoming_outsource_count = incoming_jobs.count()
                incoming_jobs = incoming_jobs.order_by("-updated_at", "-id")
                if page_obj.number == 1:
                    incoming_outsource_jobs = list(incoming_jobs[:30])
        except Exception:
            logger.exception(
                "Could not load accepted incoming outsource jobs",
                extra={"organization_id": organization_id},
            )

    status_counts = counts.aggregate(
        total=Count("id"),
        received=Count("id", filter=Q(status="received")),
        waiting_coordination=Count("id", filter=Q(status="waiting_coordination")),
        waiting_part=Count("id", filter=Q(status="waiting_part")),
        checking=Count("id", filter=Q(status="checking")),
        repairing=Count("id", filter=Q(status="repairing")),
        outsourced=Count("id", filter=Q(status="outsourced")),
        done=Count("id", filter=Q(status="done")),
        returned=Count("id", filter=Q(status="returned")),
        delivered=Count("id", filter=Q(status="delivered")),
    )
    status_counts["repairing"] += incoming_outsource_count
    status_counts["total"] += incoming_outsource_count
    filters = {
        "q": query,
        "model": model_filter,
        "imei": imei_filter,
        "phone": phone_filter,
        "family": family_filter,
        "status": status_filter or "",
        "sort": sort_key,
    }
    pagination_params = request.GET.copy()
    pagination_params.pop("page", None)
    return render(
        request,
        "repairs/list.html",
        {
            "repairs": repairs,
            "incoming_outsource_jobs": incoming_outsource_jobs,
            "incoming_outsource_count": incoming_outsource_count,
            "page_obj": page_obj,
            "pagination_query": pagination_params.urlencode(),
            "ai_repair_guide_enabled": request.user.is_superuser or has_module_access(panel_organization_for_feature(request.user, request), "ai-repair-guide"),
            "filters": filters,
            **status_counts,
        },
    )

@login_required(login_url="/login/")
def repair_detail(request, repair_id):
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer", "invoice", "organization"),
        pk=repair_id,
    )
    part_requests = [
        _decorate_part_request_for_market(item)
        for item in repair.part_requests.prefetch_related("offers", "offers__seller").order_by("-created_at")
    ]
    issue_costs = list(repair.issue_costs.select_related("technician", "inventory_part").order_by("id"))
    notifications = repair.notifications.order_by("-created_at")[:10]
    try:
        invoice = repair.invoice
    except Invoice.DoesNotExist:
        invoice = Invoice.objects.filter(repair=repair).first()
    amounts = invoice_amounts(invoice, repair) if invoice else {"payable": Decimal("0")}
    feedback = RepairFeedback.all_objects.filter(repair=repair).first()
    can_return_to_cycle = False
    return_deadline = None
    if repair.status == "delivered":
        workshop = WorkshopProfile.current()
        return_deadline = (repair.delivered_at or repair.created_at) + timedelta(days=int(workshop.return_grace_days or 0))
        can_return_to_cycle = timezone.now() <= return_deadline
    feedback_deadline = (repair.delivered_at + timedelta(days=3)) if repair.delivered_at else None
    workshop_feedback_open = bool(
        repair.status == "delivered"
        and feedback_deadline
        and timezone.now() <= feedback_deadline
        and not getattr(feedback, "workshop_submitted_at", None)
    )
    money = lambda value: Decimal(value or 0)
    report_parts_buy = sum((money(row.part_buy_price) for row in issue_costs), Decimal("0"))
    report_parts_profit = sum((money(row.part_profit) for row in issue_costs), Decimal("0"))
    report_technician = sum((money(row.technician_fee) for row in issue_costs), Decimal("0"))
    report_shop_profit = sum((money(row.shop_profit) for row in issue_costs), Decimal("0"))
    report_extra = sum((money(row.extra_cost) for row in issue_costs), Decimal("0"))
    report_operations_total = sum((money(row.repair_cost) for row in issue_costs), Decimal("0"))
    report_invoice_total = money(getattr(invoice, "total_cost", 0))
    report_discount = money(getattr(invoice, "discount_amount", 0))
    report_deposit = money(getattr(invoice, "deposit_amount", 0))
    report_paid = money(getattr(invoice, "paid_amount", 0))
    report_revenue = max(report_invoice_total - report_discount, Decimal("0")) if invoice else report_operations_total
    report_direct_cost = report_parts_buy + report_technician + report_extra
    report_net_profit = report_revenue - report_direct_cost
    experience_organization = getattr(request, "organization", None) or getattr(repair, "organization", None)
    can_submit_repair_experience = False
    if (
        experience_organization
        and repair.organization_id == experience_organization.pk
        and repair.repair_result == "success"
        and repair.status == "delivered"
    ):
        can_submit_repair_experience = experience_organization.owner_id == request.user.pk or OrganizationMembership.objects.filter(
            organization_id=experience_organization.pk,
            user_id=request.user.pk,
            status="active",
            role__in=["owner", "admin", "manager"],
        ).exists()
    repair_report = {
        "parts_buy": report_parts_buy, "parts_sell": report_parts_buy + report_parts_profit,
        "parts_profit": report_parts_profit, "technician": report_technician,
        "shop_profit": report_shop_profit, "extra": report_extra,
        "operations_total": report_operations_total, "invoice_total": report_invoice_total,
        "discount": report_discount, "deposit": report_deposit, "paid": report_paid,
        "revenue": report_revenue, "direct_cost": report_direct_cost, "net_profit": report_net_profit,
        "margin": ((report_net_profit / report_revenue * 100) if report_revenue else Decimal("0")),
    }
    if request.method == "POST" and request.POST.get("action") == "resend_reception_receipt":
        if repair_problem_meta(repair).get("نوع قبض") == "فقط چاپی":
            messages.error(request, "نوع این قبض «فقط چاپی» است و رسید پیامکی برای آن ارسال نمی‌شود.")
            return redirect("repairs:detail", repair_id=repair.id)
        queued = queue_sms_from_template(
            request,
            repair,
            "repair_received",
            kind="repair_received_sms",
            force=True,
        )
        if queued:
            messages.success(request, "رسید پذیرش این قبض دوباره در صف پیامک قرار گرفت.")
        else:
            messages.error(request, "قالب پذیرش جدید فعال نیست یا شماره مشتری معتبر نیست.")
        return redirect("repairs:detail", repair_id=repair.id)

    if request.method == "POST" and request.POST.get("action") == "resend_delivery_account_summary":
        if repair.status != "delivered":
            messages.error(request, "ارسال مجدد خلاصه حساب فقط برای پرونده تحویل‌شده فعال است.")
        elif queue_delivery_account_summary(request, repair, invoice=invoice, force=True):
            messages.success(request, "خلاصه حساب این قبض دوباره در صف پیامک قرار گرفت.")
        else:
            messages.error(request, "قالب خلاصه حساب فعال نیست یا اطلاعات مشتری کامل نیست.")
        return redirect("repairs:detail", repair_id=repair.id)
    if request.method == "POST" and request.POST.get("action") == "resend_ready_notification":
        if repair.status != "done":
            messages.error(request, "ارسال پیام آماده تحویل فقط برای پذیرش‌های آماده تحویل فعال است.")
        elif queue_sms_from_template(
            request,
            repair,
            "ready_customer",
            kind="ready_customer",
            force=True,
        ):
            messages.success(request, "پیام آماده‌بودن دستگاه دوباره در صف ارسال قرار گرفت.")
        else:
            messages.error(request, "قالب پیام آماده تحویل فعال نیست یا شماره مشتری معتبر نیست.")
        return redirect(f"{reverse('repairs:list')}?status=done")
    if request.method == "POST" and request.POST.get("action") == "workshop_customer_rating":
        feedback = RepairFeedback.all_objects.filter(repair=repair).first()
        feedback_deadline = (repair.delivered_at + timedelta(days=3)) if repair.delivered_at else None
        if repair.status != "delivered":
            messages.error(request, "امتیازدهی به مشتری بعد از تحویل نهایی پرونده فعال می‌شود.")
            return redirect("repairs:detail", repair_id=repair.id)
        if feedback and feedback.workshop_submitted_at:
            messages.warning(request, "امتیاز این طرف قبلاً ثبت شده و قابل تغییر نیست.")
            return redirect("repairs:detail", repair_id=repair.id)
        if not feedback_deadline or timezone.now() > feedback_deadline:
            messages.error(request, "مهلت سه‌روزه امتیازدهی این پرونده پایان یافته است.")
            return redirect("repairs:detail", repair_id=repair.id)
        score = int(only_digits(request.POST.get("workshop_customer_score")) or 0)
        if score < 1 or score > 5:
            messages.error(request, "امتیاز مشتری باید بین ۱ تا ۵ باشد.")
            return redirect("repairs:detail", repair_id=repair.id)
        feedback, _created = RepairFeedback.all_objects.get_or_create(repair=repair, defaults={"organization_id": repair.organization_id})
        feedback.workshop_customer_score = score
        feedback.workshop_customer_note = normalize_digits(request.POST.get("workshop_customer_note", "")).strip()
        feedback.workshop_submitted_by = request.user
        feedback.workshop_submitted_at = timezone.now()
        feedback.save(update_fields=["workshop_customer_score", "workshop_customer_note", "workshop_submitted_by", "workshop_submitted_at", "updated_at"])
        messages.success(request, "امتیاز مشتری برای این پذیرش ثبت شد.")
        return redirect("repairs:detail", repair_id=repair.id)
    try:
        visible_device_password = repair.get_device_password()
    except Exception:
        logger.exception("Could not decrypt repair device password", extra={"repair_id": repair.id})
        visible_device_password = ""
    outsource_origin_job = outsource_target_job_for_repair(repair)
    return render(request, "repairs/detail.html", {
        "repair": repair,
        "outsource_origin_job": outsource_origin_job,
        "invoice": invoice,
        "payable_amount": amounts["payable"],
        "payable_amount_display": money_display(amounts["payable"]),
        "part_requests": part_requests,
        "issue_costs": issue_costs,
        "notifications": notifications,
        "feedback": feedback,
        "feedback_deadline": feedback_deadline,
        "workshop_feedback_open": workshop_feedback_open,
        "repair_report": repair_report,
        "can_return_to_cycle": can_return_to_cycle,
        "can_delete_untouched": can_delete_untouched_repair(repair),
        "can_submit_repair_experience": can_submit_repair_experience,
        "return_deadline": return_deadline,
        "customer_feedback_url": customer_review_url(request, repair),
        "repair_status_label": status_label(repair.status),
        "visible_device_password": visible_device_password,
        "ai_repair_guide_enabled": request.user.is_superuser or has_module_access(panel_organization_for_feature(request.user, request), "ai-repair-guide"),
        "delivery_completed_now": repair.status == "delivered" and request.GET.get("delivery") == "complete",
    })

def repair_set_status(request, repair_id, status):
    allowed = {value for value, _label in Repair.STATUS}
    if request.method == "POST" and status in allowed:
        if status == "delivered":
            return redirect("repairs:deliver", repair_id=repair_id)
        if status == "waiting_part":
            return redirect("repairs:waiting_part", repair_id=repair_id)
        if status == "outsourced":
            return redirect("repairs:repair_outsource", repair_id=repair_id)
        repair = get_object_or_404(Repair.objects.select_related("device", "device__customer"), pk=repair_id)
        repair.status = status
        if status in {"repairing", "checking"}:
            repair.repair_result = "pending"
            repair.save(update_fields=["status", "repair_result"])
            transaction.on_commit(lambda: safe_sync_repair_observations(repair))
            closed_count = close_open_part_requests_for_repair(repair, "پرونده به صف در حال اقدام منتقل شد")
            if closed_count:
                messages.info(request, f"{closed_count} درخواست قطعه باز بسته شد و امکان پیشنهاد جدید لغو شد.")
            if status_sms_requested(request):
                queue_generic_status_sms(request, repair, include_price=status_sms_with_price(request))
            messages.success(request, "پرونده به صف در حال اقدام منتقل شد.")
            return redirect(f"{reverse('repairs:list')}?status={status}")
        repair.save(update_fields=["status"])
        transaction.on_commit(lambda: safe_sync_repair_observations(repair))
        if status == "done" and status_sms_requested(request):
            notify_ready_for_delivery(request, repair, include_price=status_sms_with_price(request))
    return redirect("repairs:list")

def can_delete_untouched_repair(repair):
    """Allow deletion only before any operational or financial work exists."""
    if repair.status != "repairing" or repair.repair_result != "pending" or (repair.result_note or "").strip():
        return False
    actioned_issue = repair.issue_costs.filter(
        Q(technician__isnull=False)
        | Q(assigned_by__isnull=False)
        | Q(inventory_part__isnull=False)
        | Q(is_done=True)
        | Q(part_buy_price__gt=0)
        | Q(part_profit__gt=0)
        | Q(technician_fee__gt=0)
        | Q(shop_profit__gt=0)
        | Q(extra_cost__gt=0)
        | ~Q(part_name="")
        | ~Q(note="")
        | ~Q(technician_proposed_status="")
    ).exists()
    if actioned_issue or repair.part_requests.exists() or repair.inventory_movements.exists():
        return False
    invoice = Invoice.all_objects.filter(repair=repair).first()
    if invoice:
        if any(safe_money(getattr(invoice, field, 0)) > 0 for field in (
            "total_cost", "deposit_amount", "paid_amount", "discount_amount", "credit_amount"
        )):
            return False
        if FinancialTransaction.all_objects.filter(invoice=invoice).exists():
            return False
    if repair.payment_transactions.exists() or repair.ai_guidances.exists():
        return False
    return True

@require_POST
def repair_delete_untouched(request, repair_id):
    repair = get_object_or_404(Repair.objects.select_related("device"), pk=repair_id)
    if not can_delete_untouched_repair(repair):
        messages.error(request, "این پذیرش دارای اقدام عملیاتی یا سابقه مالی است و برای حفظ سوابق قابل حذف نیست.")
        return redirect("repairs:detail", repair_id=repair.id)
    code = repair.code
    try:
        with transaction.atomic():
            repair.delete()
    except ProtectedError:
        messages.error(request, "این پذیرش به یک سابقه محافظت‌شده متصل است و حذف نشد.")
        return redirect("repairs:detail", repair_id=repair_id)
    messages.success(request, f"پذیرش {code} که هنوز هیچ اقدامی روی آن انجام نشده بود حذف شد.")
    return redirect(f"{reverse('repairs:list')}?status=repairing")

@require_http_methods(["POST"])
def repair_delivery_otp(request, repair_id):
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"),
        pk=repair_id,
        status="done",
    )
    customer = repair.device.customer
    owner_phone = normalize_phone(customer.phone)
    if not re.fullmatch(r"09\d{9}", owner_phone or ""):
        return JsonResponse({"ok": False, "error": "شماره موبایل مالک برای ارسال کد معتبر نیست."}, status=400)
    action = (request.POST.get("action") or "send").strip()
    first_name = normalize_digits(request.POST.get("recipient_first_name", "")).strip()
    last_name = normalize_digits(request.POST.get("recipient_last_name", "")).strip()
    if len(first_name) < 2 or len(last_name) < 2:
        return JsonResponse({"ok": False, "error": "نام و نام خانوادگی مراجعه‌کننده را کامل وارد کنید."}, status=400)
    if action == "send":
        result = create_and_send_otp(
            request,
            owner_phone,
            "delivery_proxy",
            context_extra={
                "repair_code": repair.code,
                "recipient_first_name": first_name,
                "recipient_last_name": last_name,
            },
        )
        if not result.success:
            return JsonResponse({"ok": False, "error": result.error}, status=400)
        return JsonResponse({
            "ok": True,
            "token": result.token,
            "expires_in": result.expires_in,
            "debug_code": result.debug_code,
            "workshop_code": result.workshop_code,
            "message": "همین کد ۵ رقمی برای مالک دستگاه ارسال شد و در پنل تعمیرگاه نیز نمایش داده می‌شود.",
        })
    if action == "verify":
        token = (request.POST.get("token") or "").strip()
        code = only_digits(request.POST.get("code"))
        result = verify_otp(token, owner_phone, "delivery_proxy", code)
        if not result.success:
            return JsonResponse({"ok": False, "error": result.error}, status=400)
        return JsonResponse({"ok": True, "token": result.token, "message": "هویت تحویل‌گیرنده با تأیید مالک ثبت شد."})
    return JsonResponse({"ok": False, "error": "عملیات نامعتبر است."}, status=400)

@require_http_methods(["GET"])
def map_reverse_geocode(request):
    try:
        lat = float(normalize_digits(request.GET.get("lat", "")))
        lng = float(normalize_digits(request.GET.get("lng", "")))
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "error": "مختصات معتبر نیست."}, status=400)
    try:
        payload = reverse_geocode(lat, lng)
    except ValueError:
        return JsonResponse({"ok": False, "error": "مختصات انتخاب‌شده خارج از محدوده ایران است."}, status=400)
    except RuntimeError:
        return JsonResponse({
            "ok": False,
            "error": "تبدیل مختصات به آدرس انجام نشد؛ آدرس را دستی تکمیل کنید.",
            "coordinates": f"{lat:.7f},{lng:.7f}",
        }, status=502)
    return JsonResponse({"ok": True, **payload})

@require_http_methods(["GET"])
def map_forward_geocode(request):
    query = normalize_digits(request.GET.get("q", "")).strip()
    if len(query) < 2:
        return JsonResponse({"ok": False, "error": "عبارت جستجو کوتاه است."}, status=400)
    try:
        results = forward_geocode(query, limit=5)
    except RuntimeError:
        return JsonResponse({"ok": False, "error": "جستجوی موقعیت در دسترس نیست."}, status=502)
    return JsonResponse({"ok": True, "results": results})

def queue_customer_survey_after_delivery(request, repair):
    if RepairNotification.objects.filter(repair=repair, template_code="customer_survey_invite").exists():
        return None
    return queue_sms_from_template(
        request, repair, "customer_survey_invite", kind="custom_sms", force=True,
        context_extra={"short_link": customer_review_url(request, repair)},
    )


def _delivery_completion_response(request, repair):
    """Send eligible workshop managers to the technical-experience form."""
    detail_url = f"{reverse('repairs:detail', args=[repair.pk])}?delivery=complete"
    organization = getattr(request, "organization", None)
    if (
        repair.repair_result == "success"
        and repair.status == "delivered"
        and organization
        and organization.pk == repair.organization_id
    ):
        can_submit = organization.owner_id == request.user.pk or OrganizationMembership.objects.filter(
            organization_id=organization.pk,
            user_id=request.user.pk,
            status="active",
            role__in=["owner", "admin", "manager"],
        ).exists()
        if can_submit:
            return redirect("blog:submit_repair_experience", repair_id=repair.pk)
    return redirect(detail_url)

def repair_deliver(request, repair_id):
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"),
        pk=repair_id,
        status="done",
    )
    ensure_active_cashbox(getattr(request, "organization", None) or repair.organization_id)
    invoice = Invoice.objects.filter(repair=repair).first()
    customer_request = CustomerRepairRequest.objects.filter(repair=repair).first()
    customer = repair.device.customer
    errors = {}
    posted = {}
    failed_refund_amount = Decimal("0")
    delivery_imei = ""
    warranty_plans = list(WarrantyPlan.objects.filter(is_active=True).order_by("-is_default", "duration_days", "title"))
    existing_warranty = RepairWarranty.objects.filter(repair=repair).select_related("plan").first()
    selected_warranty_plan = None

    if invoice and safe_money(invoice.deposit_amount) == 0:
        problem_deposit = repair_problem_money(repair, "مبلغ بیعانه")
        if problem_deposit:
            invoice.deposit_amount = problem_deposit

    if request.method == "POST" and request.POST.get("action") == "send_bank_account_sms":
        bank_id = only_digits(request.POST.get("bank_id"))
        bank = BankAccount.objects.filter(pk=int(bank_id), is_active=True).first() if bank_id else None
        if not bank or not only_digits(bank.card_number):
            return JsonResponse({"ok": False, "error": "حساب بانکی یا شماره کارت معتبر انتخاب نشده است."}, status=400)
        customer_phone = normalize_phone(getattr(customer, "phone", ""))
        if not re.fullmatch(r"09\d{9}", customer_phone or ""):
            return JsonResponse({"ok": False, "error": "شماره موبایل معتبر برای مشتری ثبت نشده است."}, status=400)
        try:
            amount_due = invoice_amounts(invoice, repair)["payable"] if invoice else Decimal("0")
            workshop = WorkshopProfile.current()
            account_holder = (workshop.owner_name or workshop.name or "").strip()
            notification = queue_sms_from_template(
                request,
                repair,
                "card_transfer_account",
                kind="custom_sms",
                force=True,
                context_extra={
                    "bank_name": bank.name,
                    "card_number": only_digits(bank.card_number),
                    "account_holder": account_holder,
                    "amount_due": money_display(amount_due),
                },
            )
            if not notification:
                customer_name = (getattr(customer, "full_name", "") or str(customer)).strip()
                message = (
                    f"{customer_name} عزیز؛ اطلاعات پرداخت قبض {repair.code}: "
                    f"بانک {bank.name}، شماره کارت {only_digits(bank.card_number)}، "
                    f"صاحب حساب {account_holder}. مانده فعلی: {money_display(amount_due)} تومان."
                )
                RepairNotification.objects.create(
                    repair=repair, kind="custom_sms", channel="sms",
                    recipient=customer_phone, message=message,
                    template_code="card_transfer_account", send_mode="text",
                    pattern_code="", pattern_params={}, delivery_status="queued", is_sent=False,
                )
        except Exception:
            logger.exception(
                "Could not queue card transfer account SMS",
                extra={"repair_id": repair.id, "bank_id": bank.id},
            )
            return JsonResponse(
                {"ok": False, "error": "ارسال اطلاعات کارت در سرور کامل نشد؛ لطفاً دوباره تلاش کنید."},
                status=500,
            )
        return JsonResponse({"ok": True, "message": "اطلاعات کارت‌به‌کارت در صف پیامک قرار گرفت."})

    if request.method == "POST":
        posted = request.POST
        warranty_plan_id = only_digits(request.POST.get("warranty_plan_id"))
        if repair.repair_result == "success" and warranty_plan_id:
            selected_warranty_plan = next((plan for plan in warranty_plans if str(plan.id) == warranty_plan_id), None)
            if not selected_warranty_plan:
                errors["warranty_plan"] = "نوع گارانتی انتخاب‌شده معتبر یا فعال نیست."
        if repair.repair_result == "success" and not repair.device.imei:
            delivery_imei = only_digits(request.POST.get("delivery_imei"))
            validation = validate_imei(delivery_imei) if delivery_imei else None
            if delivery_imei and (not validation.ok or validation.mode == "manual_off"):
                errors["delivery_imei"] = "IMEI واردشده معتبر نیست؛ آن را خالی بگذارید یا شماره ۱۵ رقمی صحیح وارد کنید."
            elif delivery_imei and Repair.all_objects.filter(device__imei=delivery_imei).exclude(pk=repair.pk).exclude(
                status__in=["delivered", "returned"]
            ).exists():
                errors["delivery_imei"] = "این IMEI روی یک پذیرش فعال دیگر ثبت شده است؛ ابتدا آن پرونده را تعیین تکلیف کنید."

        def save_delivery_imei():
            if not delivery_imei or errors.get("delivery_imei"):
                return
            repair.device.imei = delivery_imei
            repair.device.tac = delivery_imei[:8]
            repair.device.save(update_fields=["imei", "tac"])
            payload = {
                "imei": delivery_imei,
                "brand": repair.device.brand or "نامشخص",
                "technical_model": repair.device.technical_model or repair.device.model or "مدل نامشخص",
                "marketing_name": repair.device.marketing_name or repair.device.model or "مدل نامشخص",
                "source": "catalog",
            }
            try:
                persist_imei_identity_after_acceptance(
                    payload,
                    organization=getattr(repair, "organization", None),
                )
            except Exception:
                logger.exception(
                    "Failed to persist delivery IMEI identity",
                    extra={"repair_id": repair.id, "imei": delivery_imei},
                )
        delivery_note = request.POST.get("delivery_note", "").strip()
        discount_amount = positive_money(request.POST.get("discount_amount"))
        cash_amount = positive_money(request.POST.get("cash_amount"))
        transfer_amount = positive_money(request.POST.get("transfer_amount"))
        card_amount = positive_money(request.POST.get("card_amount"))
        courier_amount = positive_money(request.POST.get("courier_amount"))
        check_amount = positive_money(request.POST.get("check_amount"))
        # Debt is calculated from the unpaid remainder; users do not need to
        # type it manually. Optional select IDs must not pass an empty string to
        # integer primary-key filters.
        credit_amount = Decimal("0")
        card_reader_id = only_digits(request.POST.get("card_reader", ""))
        transfer_bank_id = only_digits(request.POST.get("transfer_bank", ""))
        cash_box_id = only_digits(request.POST.get("cash_box", ""))
        card_reader = (
            CardReader.objects.filter(pk=int(card_reader_id), is_active=True).select_related("bank").first()
            if card_reader_id else None
        )
        transfer_bank = (
            BankAccount.objects.filter(pk=int(transfer_bank_id), is_active=True).first()
            if transfer_bank_id else None
        )
        cash_box = (
            CashBox.objects.filter(pk=int(cash_box_id), is_active=True).first()
            if cash_box_id else None
        )
        if not cash_box and (cash_amount > 0 or courier_amount > 0):
            cash_box = CashBox.objects.filter(is_active=True, is_default=True).first()
        check_number = normalize_digits(request.POST.get("check_number", "")).strip()
        check_due_date = normalize_digits(request.POST.get("check_due_date", "")).strip()
        check_owner_name = normalize_digits(request.POST.get("check_owner_name", "")).strip()
        check_recipient_national_id = only_digits(request.POST.get("check_recipient_national_id", ""))
        check_description = normalize_digits(request.POST.get("check_description", "")).strip()
        recipient_type = request.POST.get("delivery_recipient_type") or "owner"
        recipient_first_name = normalize_digits(request.POST.get("delivery_recipient_first_name", "")).strip()
        recipient_last_name = normalize_digits(request.POST.get("delivery_recipient_last_name", "")).strip()
        delivery_otp_token = (request.POST.get("delivery_otp_token") or "").strip()
        delivery_challenge = None
        if recipient_type == "proxy":
            if len(recipient_first_name) < 2 or len(recipient_last_name) < 2:
                errors["delivery_recipient"] = "نام و نام خانوادگی مراجعه‌کننده را کامل وارد کنید."
            else:
                delivery_challenge = verified_challenge(delivery_otp_token, normalize_phone(customer.phone), "delivery_proxy")
                if not delivery_challenge:
                    errors["delivery_recipient"] = "کد تأیید مالک هنوز تأیید نشده یا منقضی شده است."
                else:
                    otp_context = delivery_challenge.context_data or {}
                    if (
                        otp_context.get("repair_code") != str(repair.code)
                        or otp_context.get("recipient_first_name") != recipient_first_name
                        or otp_context.get("recipient_last_name") != recipient_last_name
                    ):
                        errors["delivery_recipient"] = "نام تحویل‌گیرنده بعد از ارسال کد تغییر کرده است؛ کد جدید دریافت کنید."
                        delivery_challenge = None

        if invoice and repair.repair_result == "success":
            amounts = invoice_amounts(invoice, repair, posted_discount=discount_amount)
            expected = amounts["payable"]
            actual_receipt_total = cash_amount + transfer_amount + card_amount + courier_amount + check_amount
            credit_amount = max_zero(expected - actual_receipt_total)
            settlement_total = actual_receipt_total + credit_amount
            colleague_overpayment = Decimal("0")

            if discount_amount > safe_money(invoice.total_cost):
                errors["payment_total"] = "مبلغ تخفیف نمی‌تواند از مبلغ کل بیشتر باشد."
            elif actual_receipt_total > expected and not customer.is_colleague:
                errors["payment_total"] = (
                    f"جمع مبلغ‌ها از مانده قابل تسویه بیشتر است. مانده این قبض {money_display(expected)} تومان است، "
                    f"ولی جمع فعلی {money_display(settlement_total)} تومان شده. برای مشتری عادی اضافه‌پرداخت مجاز نیست."
                )
            elif card_amount > 0 and not card_reader:
                errors["payment_total"] = "برای مبلغ کارت‌خوان، انتخاب دستگاه کارت‌خوان مقصد الزامی است."
            elif transfer_amount > 0 and not transfer_bank:
                errors["payment_total"] = "برای مبلغ کارت‌به‌کارت، حساب بانکی مقصد الزامی است."
            elif (cash_amount > 0 or courier_amount > 0) and not cash_box:
                errors["payment_total"] = "برای دریافت نقدی/تسویه پیک، صندوق نقدی مقصد الزامی است."
            elif check_amount > 0 and (not check_number or not check_due_date or not check_owner_name):
                errors["payment_total"] = "برای پرداخت با چک، ثبت شماره چک، تاریخ سررسید و صاحب چک الزامی است."
            elif check_amount > 0 and check_recipient_national_id and len(check_recipient_national_id) != 10:
                errors["payment_total"] = "کد ملی گیرنده چک باید دقیقاً ۱۰ رقم باشد."
            elif actual_receipt_total > expected and customer.is_colleague:
                colleague_overpayment = actual_receipt_total - expected

            raw_payment_parts = {
                "cash": cash_amount,
                "transfer": transfer_amount,
                "card": card_amount,
                "courier": courier_amount,
                "check": check_amount,
            }
            preview_invoice_parts = cap_payment_parts_for_invoice(raw_payment_parts, max_zero(expected - credit_amount))
            preview_overpayment_parts = {
                method: max_zero(safe_money(raw_payment_parts.get(method)) - safe_money(preview_invoice_parts.get(method)))
                for method in raw_payment_parts
            }
            if customer.is_colleague and preview_overpayment_parts.get("check", Decimal("0")) > 0:
                errors["payment_total"] = "اضافه‌پرداخت همکار با چک قابل ثبت خودکار نیست؛ مبلغ چک را دقیقاً تا سقف مانده قبض وارد کنید و اضافه‌پرداخت را با نقد/کارت/حواله ثبت کنید."

            if not errors:
                with transaction.atomic():
                    save_delivery_imei()
                    invoice_receipt_cap = max_zero(expected - credit_amount)
                    invoice_payment_parts = cap_payment_parts_for_invoice(raw_payment_parts, invoice_receipt_cap)
                    invoice_receipt_total = sum(invoice_payment_parts.values(), Decimal("0"))
                    invoice.discount_amount = discount_amount
                    invoice.deposit_amount = amounts["deposit"]
                    invoice.credit_amount = credit_amount
                    invoice.paid_amount = safe_money(invoice.paid_amount) + invoice_receipt_total
                    remaining_debt = max_zero(
                        safe_money(invoice.total_cost)
                        - invoice.discount_amount
                        - invoice.deposit_amount
                        - invoice.paid_amount
                    )
                    invoice.is_paid = remaining_debt == 0
                    if invoice.is_paid and not invoice.paid_at:
                        invoice.paid_at = timezone.now()
                    invoice.save(
                        update_fields=[
                            "discount_amount",
                            "deposit_amount",
                            "credit_amount",
                            "paid_amount",
                            "is_paid",
                            "paid_at",
                        ]
                    )
                    create_delivery_receipts(
                        invoice,
                        repair,
                        invoice_payment_parts,
                        check_number=check_number,
                        check_due_date=check_due_date,
                        check_owner_name=check_owner_name,
                        check_recipient_national_id=check_recipient_national_id,
                        check_description=check_description,
                        card_reader=card_reader,
                        transfer_bank=transfer_bank,
                        cash_box=cash_box,
                    )
                    if colleague_overpayment > 0:
                        overpayment_parts = {
                            method: max_zero(safe_money(raw_payment_parts.get(method)) - safe_money(invoice_payment_parts.get(method)))
                            for method in raw_payment_parts
                        }
                        record_colleague_overpayment(
                            repair, invoice, overpayment_parts, card_reader=card_reader,
                            transfer_bank=transfer_bank, cash_box=cash_box,
                        )
                        log_internal_notification_once(
                            repair,
                            "customer_paid",
                            f"اضافه‌پرداخت همکار بابت قبض {repair.code}: {money_display(colleague_overpayment)} تومان به عنوان بستانکاری نقدی قابل رهگیری ثبت شد.",
                            customer_review_url(request, repair),
                        )
                    if invoice_receipt_total > 0:
                        log_internal_notification_once(
                            repair,
                            "customer_paid",
                            f"دریافت هنگام تحویل قبض {repair.code}: {money_display(invoice_receipt_total)} تومان",
                            customer_review_url(request, repair),
                        )
                    if courier_amount > 0:
                        log_internal_notification_once(
                            repair,
                            "customer_paid",
                            f"تسویه از پیک برای قبض {repair.code}: {money_display(courier_amount)} تومان",
                            customer_review_url(request, repair),
                        )
                    debt_description = f"بدهی تحویل قبض {repair.code}"
                    outsource_target_job = outsource_target_job_for_repair(repair)
                    if credit_amount > 0 and not outsource_target_job:
                        party = account_party_for_customer(customer)
                        debt_tx, _created = FinancialTransaction.objects.update_or_create(
                            organization=getattr(repair, "organization", None),
                            invoice=invoice,
                            kind="party_debt",
                            description=debt_description,
                            defaults={
                                "amount": credit_amount,
                                "method": "cash",
                                "party": party,
                                "transaction_date": timezone.localdate(),
                                "document_date": format_jalali_date(timezone.localtime(timezone.now())),
                            },
                        )
                        log_internal_notification_once(
                            repair,
                            "pay_on_delivery",
                            f"برای قبض {repair.code} مبلغ {money_display(credit_amount)} تومان به عنوان نسیه/بدهی در حساب طرف ثبت شد.",
                            customer_review_url(request, repair),
                        )
                    elif credit_amount <= 0:
                        delete_financial_transactions_safely(FinancialTransaction.objects.filter(
                            organization=getattr(repair, "organization", None),
                            invoice=invoice,
                            kind="party_debt",
                            description=debt_description,
                        ))
                    # The inter-workshop receivable is already recorded by the outsource ledger.
                    # Do not create a second customer debt from the target work-order invoice.

                    repair.status = "delivered"
                    repair.delivered_at = timezone.now()
                    repair.delivery_recipient_type = recipient_type
                    repair.delivery_recipient_first_name = recipient_first_name if recipient_type == "proxy" else ""
                    repair.delivery_recipient_last_name = recipient_last_name if recipient_type == "proxy" else ""
                    repair.delivery_owner_otp_verified_at = timezone.now() if delivery_challenge else None
                    repair.delivery_verified_by = request.user if delivery_challenge else None
                    if delivery_note:
                        delivery_line = f"تحویل: {delivery_note}"
                        repair.result_note = "\n".join(part for part in [repair.result_note, delivery_line] if part)
                    repair.save(update_fields=["status", "result_note", "delivered_at", "delivery_recipient_type", "delivery_recipient_first_name", "delivery_recipient_last_name", "delivery_owner_otp_verified_at", "delivery_verified_by"])
                    transaction.on_commit(lambda: safe_sync_repair_observations(repair))
                    if delivery_challenge:
                        consume_challenge(delivery_challenge)
                    if selected_warranty_plan and not existing_warranty:
                        warranty, _ = explicitly_issue_warranty(repair, selected_warranty_plan)
                    else:
                        warranty = issue_warranty_for_repair(repair)
                    if status_sms_requested(request):
                        if warranty:
                            queue_sms_from_template(request, repair, "delivered_warranty", kind="delivered_warranty_sms", warranty=warranty, force=True)
                        queue_delivery_completion_sms(request, repair, invoice=invoice, force=True)
                        queue_customer_survey_after_delivery(request, repair)
                    # Account settlement is independent of the delivery-status SMS switch.
                    queue_account_settled_sms(request, repair, invoice=invoice)
                if status_sms_requested(request):
                    queue_delivery_account_summary(request, repair, invoice=invoice, force=True)
                return _delivery_completion_response(request, repair)
        else:
            if errors:
                pass
            else:
                if invoice and repair.repair_result in {"failed", "no_action"}:
                    failed_refund_amount = settle_failed_repair_invoice(repair)
                repair.status = "delivered"
                repair.delivered_at = timezone.now()
                repair.delivery_recipient_type = recipient_type
                repair.delivery_recipient_first_name = recipient_first_name if recipient_type == "proxy" else ""
                repair.delivery_recipient_last_name = recipient_last_name if recipient_type == "proxy" else ""
                repair.delivery_owner_otp_verified_at = timezone.now() if delivery_challenge else None
                repair.delivery_verified_by = request.user if delivery_challenge else None
            if not errors and delivery_note:
                delivery_line = f"تحویل: {delivery_note}"
                repair.result_note = "\n".join(part for part in [repair.result_note, delivery_line] if part)
            if not errors:
                save_delivery_imei()
                repair.save(update_fields=["status", "result_note", "delivered_at", "delivery_recipient_type", "delivery_recipient_first_name", "delivery_recipient_last_name", "delivery_owner_otp_verified_at", "delivery_verified_by"])
                transaction.on_commit(lambda: safe_sync_repair_observations(repair))
                if delivery_challenge:
                    consume_challenge(delivery_challenge)
                if selected_warranty_plan and not existing_warranty:
                    warranty, _ = explicitly_issue_warranty(repair, selected_warranty_plan)
                else:
                    warranty = issue_warranty_for_repair(repair)
                if status_sms_requested(request):
                    if warranty:
                        queue_sms_from_template(request, repair, "delivered_warranty", kind="delivered_warranty_sms", warranty=warranty, force=True)
                    queue_delivery_completion_sms(request, repair, invoice=invoice, force=True)
                    queue_customer_survey_after_delivery(request, repair)
                    queue_delivery_account_summary(request, repair, invoice=invoice, force=True)
                return _delivery_completion_response(request, repair)

    current_discount = positive_money(posted.get("discount_amount")) if posted else None
    amounts = invoice_amounts(invoice, repair, posted_discount=current_discount)
    if repair.repair_result in {"failed", "no_action"}:
        failed_refund_amount = safe_money(amounts.get("deposit")) + safe_money(amounts.get("paid"))
    customer_debt = customer_debt_amount(customer) if customer.is_colleague else Decimal("0")
    if customer.is_colleague and invoice and not invoice.is_paid:
        # در بدهی همکار، بدهی فعلی همین قبض هم دیده می‌شود.
        customer_debt = customer_debt_amount(customer)

    delivery_issue_rows = list(
        repair.issue_costs.only(
            "title", "part_buy_price", "part_profit", "technician_fee", "shop_profit", "extra_cost"
        ).order_by("id")[:100]
    )
    highest_cost_issue = max(
        delivery_issue_rows,
        key=lambda row: sum(
            (safe_money(getattr(row, field, 0)) for field in (
                "part_buy_price", "part_profit", "technician_fee", "shop_profit", "extra_cost"
            )),
            Decimal("0"),
        ),
        default=None,
    )
    delivery_issue_summary = (highest_cost_issue.title or "").strip()
    if not delivery_issue_summary:
        for problem_line in (repair.problem or "").splitlines():
            if "عیب اعلام شده:" in problem_line:
                delivery_issue_summary = problem_line.split("عیب اعلام شده:", 1)[-1].strip()
                break
    delivery_issue_summary = delivery_issue_summary or "عیب ثبت نشده"
    device_model_image = _device_model_image_src(repair.device)

    payment_defaults = {
        "discount_amount": money_display(amounts["discount"]),
        "cash_amount": posted.get("cash_amount", "") if posted else "",
        "transfer_amount": posted.get("transfer_amount", "") if posted else "",
        "card_amount": posted.get("card_amount", "") if posted else "",
        "courier_amount": posted.get("courier_amount", "") if posted else "",
        "check_amount": posted.get("check_amount", "") if posted else "",
        "credit_amount": posted.get("credit_amount", "") if posted else "",
        "card_reader": posted.get("card_reader", "") if posted else "",
        "transfer_bank": posted.get("transfer_bank", "") if posted else "",
        "cash_box": posted.get("cash_box", "") if posted else "",
        "check_number": posted.get("check_number", "") if posted else "",
        "check_due_date": posted.get("check_due_date", "") if posted else "",
        "check_owner_name": posted.get("check_owner_name", "") if posted else "",
        "check_recipient_national_id": posted.get("check_recipient_national_id", "") if posted else "",
        "check_description": posted.get("check_description", "") if posted else "",
        "delivery_note": posted.get("delivery_note", "") if posted else "",
        "delivery_recipient_type": posted.get("delivery_recipient_type", "owner") if posted else "owner",
        "delivery_recipient_first_name": posted.get("delivery_recipient_first_name", "") if posted else "",
        "delivery_recipient_last_name": posted.get("delivery_recipient_last_name", "") if posted else "",
        "delivery_otp_token": posted.get("delivery_otp_token", "") if posted else "",
        "delivery_imei": posted.get("delivery_imei", "") if posted else "",
        "warranty_plan_id": posted.get("warranty_plan_id", str(getattr(getattr(existing_warranty, "plan", None), "id", ""))) if posted else str(getattr(getattr(existing_warranty, "plan", None), "id", "")),
    }

    context = repair_summary_context(
        request,
        repair,
        invoice=invoice,
        customer_request=customer_request,
        online_payment_settled=PaymentTransaction.objects.filter(
            repair=repair,
            status="paid",
            purpose__in=["invoice", "invoice_and_pickup"],
        ).exists(),
        amount_due=(repair.repair_result == "success" and invoice is not None and amounts["payable"] > 0),
        amounts=amounts,
        amount_total_display=money_display(amounts["total"]),
        amount_discount_display=money_display(amounts["discount"]),
        amount_deposit_display=money_display(amounts["deposit"]),
        amount_paid_display=money_display(amounts["paid"]),
        failed_refund_amount=failed_refund_amount,
        failed_refund_display=money_display(failed_refund_amount),
        amount_payable_display=money_display(amounts["payable"]),
        amount_payable_raw=int(amounts["payable"]),
        amount_total_raw=int(amounts["total"]),
        amount_deposit_raw=int(amounts["deposit"]),
        amount_paid_raw=int(amounts["paid"]),
        customer_family=customer_family_name(customer),
        colleague_debt_display=money_display(customer_debt),
        colleague_credit_limit_display=money_display(customer.credit_limit),
        colleague_credit_remaining_display=money_display(max_zero(safe_money(customer.credit_limit) - customer_debt)),
        is_colleague=customer.is_colleague,
        card_readers=CardReader.objects.filter(is_active=True).select_related("bank").order_by("-is_default", "name"),
        delivery_banks=BankAccount.objects.filter(is_active=True).order_by("-is_sms_default", "name"),
        delivery_cash_boxes=CashBox.objects.filter(is_active=True).order_by("-is_default", "title"),
        last_payment_date=last_payment_date_for_invoice(invoice, repair),
        errors=errors,
        payment_defaults=payment_defaults,
        delivery_otp_url=reverse("repairs:delivery_otp", kwargs={"repair_id": repair.id}),
        outsource_origin_job=outsource_target_job_for_repair(repair),
        owner_phone_masked=(customer.phone[:4] + "***" + customer.phone[-4:]) if customer.phone and len(customer.phone) >= 8 else customer.phone,
        warranty_plans=warranty_plans,
        existing_warranty=existing_warranty,
        delivery_issue_summary=delivery_issue_summary,
        device_model_image=device_model_image,
    )
    return render(request, "repairs/deliver.html", context)

def _dispatch_courier_for_request(request, customer_request, *, redirect_to="repairs:online_requests", delivery_mode=False):
    repair = customer_request.repair
    customer = repair.device.customer
    if not customer_request.courier_requested:
        messages.warning(request, "برای این پذیرش درخواست پیک ثبت نشده است.")
        return redirect(redirect_to)
    if customer_request.pickup_fee_required and customer_request.pickup_fee_payment_status != "paid":
        messages.warning(request, "قبل از تحویل دستگاه به پیک، پرداخت کرایه/تعمیر باید از درگاه تعمیرگاه قطعی شود.")
        return redirect(redirect_to)

    mission = None
    courier_name = "پیک"
    courier_phone = ""
    try:
        with public_schema_context():
            mission = CourierDeliveryMission.objects.select_related("assigned_courier").filter(
                workshop_id=repair.organization_id, repair_id=repair.id
            ).first()
            if delivery_mode:
                if not mission or mission.payment_status != "paid":
                    messages.warning(request, "مأموریت پیک هنوز پس از پرداخت موفق منتشر نشده است.")
                    return redirect(redirect_to)
                if mission.status == "available" or not mission.assigned_courier_id:
                    messages.warning(request, "هنوز هیچ پیکی این مأموریت را نپذیرفته است.")
                    return redirect(redirect_to)
                if mission.status == "delivered":
                    messages.info(request, "این مأموریت توسط پیک تحویل‌شده ثبت شده است.")
                    return redirect(redirect_to)
                if mission.assigned_courier_id:
                    courier_name = mission.assigned_courier.get_full_name() or mission.assigned_courier.username
                    courier_profile = AccountProfile.objects.filter(user_id=mission.assigned_courier_id).first()
                    courier_phone = (courier_profile.phone if courier_profile else "") or mission.assigned_courier.username
    except Exception:
        logger.exception("Could not resolve courier mission for handoff", extra={"repair_id": repair.id})
        messages.error(request, "وضعیت مأموریت پیک قابل بررسی نبود؛ دوباره تلاش کنید.")
        return redirect(redirect_to)

    if request.method == "POST":
        eta = int(customer_request.pickup_eta_minutes or customer_request.courier_eta_minutes or 30)
        customer_request.courier_dispatched_at = timezone.now()
        customer_request.courier_eta_minutes = eta
        customer_request.save(update_fields=["courier_dispatched_at", "courier_eta_minutes", "updated_at"])
        if mission and delivery_mode:
            with public_schema_context():
                CourierDeliveryMission.objects.filter(pk=mission.pk, status="accepted").update(
                    status="picked_up", picked_up_at=timezone.now(), updated_at=timezone.now()
                )
        action_label = "تحویل دستگاه" if delivery_mode else "دریافت دستگاه"
        extra = f" پیک: {courier_name}" + (f"، تماس: {courier_phone}" if courier_phone else "") if delivery_mode else ""
        message = (
            f"مشتری گرامی، پیک برای {action_label} قبض {repair.code} ثبت شد.{extra} "
            f"زمان تقریبی: {eta} دقیقه."
        )
        log_repair_notification(repair, "courier_dispatched", customer.phone, message, customer_review_url(request, repair))
        messages.success(request, "تحویل دستگاه از تعمیرگاه به پیک ثبت شد و وضعیت مأموریت به‌روزرسانی شد.")
    return redirect(redirect_to)

def repair_dispatch_courier(request, repair_id):
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"),
        pk=repair_id,
        status="done",
        repair_result="success",
    )
    customer_request = get_object_or_404(CustomerRepairRequest, repair=repair, courier_requested=True)
    return _dispatch_courier_for_request(request, customer_request, redirect_to=f"{reverse('repairs:list')}?status=done", delivery_mode=True)

def repair_start(request, repair_id):
    repair = get_object_or_404(Repair, pk=repair_id)
    ensure_repair_issue_costs(repair)
    if repair.status not in {"done", "delivered", "returned"}:
        repair.status = "repairing"
        repair.repair_result = "pending"
        repair.save(update_fields=["status", "repair_result"])
        closed_count = close_open_part_requests_for_repair(repair, "شروع بررسی یا ادامه تعمیر")
        if closed_count:
            messages.info(request, f"{closed_count} درخواست قطعه باز بسته شد و فروشنده‌ها دیگر نمی‌توانند پیشنهاد جدید ثبت کنند.")
        messages.success(request, "پرونده به صف در حال اقدام منتقل شد.")
    return redirect("repairs:work", repair_id=repair.id)

def repair_change_flow(request, repair_id):
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"),
        pk=repair_id,
    )
    ensure_repair_issue_costs(repair)
    if request.method == "POST":
        next_status = request.POST.get("next_status")
        if next_status == "success":
            if repair.status != "repairing":
                repair.status = "repairing"
                repair.repair_result = "pending"
                repair.save(update_fields=["status", "repair_result"])
                closed_count = close_open_part_requests_for_repair(repair, "تغییر فرآیند به ادامه تعمیر")
                if closed_count:
                    messages.info(request, f"{closed_count} درخواست قطعه باز بسته شد.")
            return redirect("repairs:work", repair_id=repair.id)
        if next_status in {"failed", "no_action"}:
            return redirect("repairs:outcome", repair_id=repair.id, result=next_status)
        if next_status == "outsourced":
            return redirect("repairs:repair_outsource", repair_id=repair.id)
        if next_status == "waiting_part":
            return redirect("repairs:waiting_part", repair_id=repair.id)
        if next_status == "waiting_coordination":
            return redirect("repairs:waiting_coordination", repair_id=repair.id)
        if next_status == "returned":
            return redirect("repairs:return_repair", repair_id=repair.id)
    return render(request, "repairs/change_flow.html", repair_summary_context(request, repair))

def repair_return(request, repair_id):
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"),
        pk=repair_id,
    )
    organization = getattr(request, "organization", None)
    workshop = WorkshopProfile.for_organization(organization) if organization else WorkshopProfile.current()
    if repair.status == "delivered":
        delivered_at = repair.delivered_at or repair.created_at
        deadline = delivered_at + timedelta(days=int(workshop.return_grace_days or 0))
        if timezone.now() > deadline:
            messages.error(request, f"مهلت مرجوعی این قبض پایان یافته است. برای این دستگاه باید پذیرش جدید ثبت شود؛ مهلت فعلی {workshop.return_grace_days} روز است.")
            return redirect("repairs:detail", repair_id=repair.id)
    reason_choices = [
        "ایراد تکرار شد",
        "مشتری بعد از تحویل مراجعه کرد",
        "کیفیت تعمیر یا قطعه مورد اعتراض است",
        "نیاز به بررسی مجدد",
        "سایر",
    ]
    if request.method == "POST":
        reason = request.POST.get("reason", "").strip()
        note = request.POST.get("note", "").strip()
        return_note = " - ".join(part for part in [reason, note] if part)
        repair.status = "repairing"
        repair.repair_result = "pending"
        repair.result_note = "\n".join(
            part for part in [repair.result_note, f"برگشت پس از تحویل: {return_note}"] if part
        )
        repair.delivered_at = None
        repair.delivery_owner_otp_verified_at = None
        repair.delivery_verified_by = None
        repair.save(update_fields=[
            "status", "repair_result", "result_note", "delivered_at",
            "delivery_owner_otp_verified_at", "delivery_verified_by",
        ])
        transaction.on_commit(lambda: safe_sync_repair_observations(repair))
        if status_sms_requested(request):
            queue_generic_status_sms(request, repair, include_price=status_sms_with_price(request))
        messages.success(request, "برگشت ثبت شد و پرونده به صف در حال اقدام منتقل شد.")
        return redirect("repairs:work", repair_id=repair.id)
    return render(
        request,
        "repairs/return_repair.html",
        repair_summary_context(request, repair, reason_choices=reason_choices),
    )

def repair_outcome(request, repair_id, result):
    if result not in {"failed", "no_action"}:
        return redirect("repairs:change_flow", repair_id=repair_id)
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"),
        pk=repair_id,
    )
    organization = getattr(request, "organization", None) or getattr(repair, "organization", None)
    owner_technician = ensure_workshop_owner_technician(organization)
    reconcile_active_workshop_technicians(organization)
    cleanup_cross_workshop_owner_technicians(organization)
    technicians = responsible_technicians_for_workshop(organization)
    reason_choices = {
        "failed": [
            "آسیب برد قابل تعمیر نیست",
            "قطعه جایگزین جواب نداد",
            "آسیب آب‌خوردگی شدید",
            "ریسک تعمیر برای اطلاعات یا دستگاه بالا است",
            "سایر",
        ],
        "no_action": [
            "انصراف مشتری",
            "عدم تایید هزینه جدید",
            "نبود قطعه در بازار",
            "عدم صرفه اقتصادی تعمیر",
            "سایر",
        ],
    }[result]
    if request.method == "POST":
        technician_id = request.POST.get("technician_id")
        technician = technicians.filter(pk=technician_id).first() if technician_id else None
        if not technician:
            messages.error(request, "برای ثبت نتیجه ناموفق یا بدون اقدام، انتخاب تعمیرکار مسئول الزامی است.")
            return redirect("repairs:outcome", repair_id=repair.id, result=result)
        reason = request.POST.get("reason", "").strip()
        note = request.POST.get("note", "").strip()
        with transaction.atomic():
            ensure_repair_issue_costs(repair)
            linked_items = list(repair.issue_costs.all())
            assigned_to_selected = False
            for item in linked_items:
                if item.technician_id == technician.id:
                    assigned_to_selected = True
                    if not item.assigned_by_id:
                        item.assigned_by = request.user
                        item.save(update_fields=["assigned_by", "updated_at"])
                elif item.technician_id is None:
                    item.technician = technician
                    item.assigned_by = request.user
                    item.note = "\n".join(x for x in [item.note, f"تعمیرکار مسئول نتیجه {dict(Repair.RESULT).get(result, result)}"] if x)
                    item.save(update_fields=["technician", "assigned_by", "note", "updated_at"])
                    assigned_to_selected = True
            if not assigned_to_selected:
                RepairIssueCost.objects.create(
                    repair=repair,
                    title="ثبت نتیجه تعمیر ناموفق" if result == "failed" else "ثبت نتیجه بدون اقدام",
                    technician=technician,
                    assigned_by=request.user,
                    note="ردیف سابقه برای ثبت تعمیرکار مسئول نتیجه نهایی پرونده.",
                    is_done=False,
                )
            repair.status = "done"
            repair.repair_result = result
            repair.result_note = " - ".join(part for part in [reason, note] if part)
            repair.save(update_fields=["status", "repair_result", "result_note"])
            outsource_synced = sync_outsource_target_result(repair, result, 0)
            collected = settle_failed_repair_invoice(repair)
            transaction.on_commit(lambda: safe_sync_repair_observations(repair))
        if collected > 0:
            if repair.device.customer.is_colleague:
                messages.info(request, f"تعمیر ناموفق ثبت شد؛ مبلغ {money_display(collected)} تومان برای همکار به عنوان بستانکاری ذخیره شد.")
            else:
                messages.info(request, f"تعمیر ناموفق ثبت شد؛ مبلغ {money_display(collected)} تومان برای عودت به مشتری ثبت شد.")
        if status_sms_requested(request):
            notify_ready_for_delivery(request, repair, include_price=status_sms_with_price(request))
        if outsource_synced:
            messages.info(request, "نتیجه واسپاری برای تعمیرگاه مبدا ارسال شد؛ پرونده مقصد از صف اقدام فعال خارج شد.")
        return redirect("repairs:list")
    return render(
        request,
        "repairs/outcome.html",
        repair_summary_context(
            request,
            repair,
            result=result,
            reason_choices=reason_choices,
            technicians=technicians,
            default_technician_id=getattr(owner_technician, "id", None),
        ),
    )

def repair_waiting_coordination(request, repair_id):
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"),
        pk=repair_id,
    )
    reason_choices = [
        "نیاز به تایید هزینه جدید",
        "نیاز به تایید زمان تحویل",
        "نیاز به هماهنگی تامین قطعه",
        "نیاز به تایید ریسک تعمیر",
        "سایر",
    ]
    if request.method == "POST":
        reason = request.POST.get("reason", "").strip()
        note = request.POST.get("note", "").strip()
        notify_customer = status_sms_requested(request)
        repair.status = "waiting_coordination"
        repair.repair_result = "pending"
        repair.result_note = " - ".join(part for part in [reason, note] if part)
        repair.save(update_fields=["status", "repair_result", "result_note"])
        transaction.on_commit(lambda: safe_sync_repair_observations(repair))
        if notify_customer:
            queued = queue_sms_from_template(
                request, repair, "repair_coordination", kind="waiting_coordination_customer", force=True,
                context_extra={"repair_result_note": repair.result_note},
            )
            if not queued:
                message = f"مشتری گرامی، ادامه تعمیر دستگاه با قبض {repair.code} نیازمند هماهنگی است: {repair.result_note}"
                log_repair_notification(repair, "waiting_coordination_customer", repair.device.customer.phone, message)
        return redirect("repairs:list")
    return render(
        request,
        "repairs/waiting_coordination.html",
        repair_summary_context(request, repair, reason_choices=reason_choices),
    )

def _supplier_party_for_issue(organization, seller_name):
    """Return the workshop-local supplier ledger row for a repair issue.

    PartSeller is a directory identity and may be shared, while AccountParty is
    the accounting counterparty owned by the workshop.  Never attach a credit
    purchase to a party from another organization.
    """
    seller_name = normalize_digits(seller_name or "").strip()
    if not organization or not seller_name:
        return None
    party = AccountParty.all_objects.filter(
        organization_id=organization.id,
        kind="internal_seller",
        name__iexact=seller_name,
    ).order_by("id").first()
    if party:
        return party
    seller = part_sellers_for_workshop(organization).filter(name__iexact=seller_name).order_by("id").first()
    return AccountParty.all_objects.create(
        organization_id=organization.id,
        name=seller_name,
        phone=normalize_phone(getattr(seller, "phone", "")),
        kind="internal_seller",
        note="فروشنده قطعه؛ ایجاد خودکار از ثبت نسیه نتیجه تعمیر.",
    )

def sync_issue_supplier_credit(issue, repair, organization):
    """Synchronize the supplier payable created by a credit part purchase.

    One repair issue owns at most one purchase-on-credit transaction.  Editing
    the amount/seller updates the same ledger row and changing away from credit
    removes the payable, so repeated form submissions cannot double the debt.
    """
    linked = FinancialTransaction.all_objects.filter(
        organization_id=getattr(organization, "id", None),
        repair_issue_cost=issue,
        kind="purchase",
    )
    amount = safe_money(getattr(issue, "part_buy_price", Decimal("0")))
    seller_name = normalize_digits(getattr(issue, "seller", "") or "").strip()
    is_credit = getattr(issue, "payment_method", "") == "credit"
    if not organization or not is_credit or amount <= 0 or not seller_name:
        delete_financial_transactions_safely(linked)
        return None

    party = _supplier_party_for_issue(organization, seller_name)
    if not party:
        delete_financial_transactions_safely(linked)
        return None
    defaults = {
        "amount": amount,
        "method": "credit",
        "party": party,
        "invoice": Invoice.all_objects.filter(repair=repair).first(),
        "description": (
            f"خرید نسیه قطعه {issue.part_name or issue.title} از {seller_name} "
            f"برای قبض {repair.code}"
        )[:240],
        "document_date": format_jalali_date(timezone.localtime(timezone.now())),
        "transaction_date": timezone.localdate(),
    }
    transaction_row, _created = FinancialTransaction.all_objects.update_or_create(
        organization_id=organization.id,
        repair_issue_cost=issue,
        kind="purchase",
        defaults=defaults,
    )
    return transaction_row

@never_cache
def repair_work(request, repair_id):
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer", "organization"),
        pk=repair_id,
    )
    organization = getattr(repair, "organization", None) or panel_organization_for_feature(request.user, request) or getattr(request, "organization", None)
    owner_technician = ensure_workshop_owner_technician(organization)
    reconcile_active_workshop_technicians(organization)
    cleanup_cross_workshop_owner_technicians(organization)
    seller_queryset = part_sellers_for_workshop(organization)
    seller_rows = []
    seller_seen = set()
    for seller in seller_queryset:
        key = (seller.name or "").strip().casefold()
        if key and key not in seller_seen:
            seller_seen.add(key)
            seller_rows.append({"name": seller.name, "phone": seller.phone, "source": "قطعه‌فروش"})
    party_qs = (
        AccountParty.all_objects.filter(kind__in=["internal_seller", "company"], organization_id=organization.id).order_by("name")
        if organization
        else AccountParty.all_objects.none()
    )
    for party in party_qs:
        key = (party.name or "").strip().casefold()
        if key and key not in seller_seen:
            seller_seen.add(key)
            seller_rows.append({"name": party.name, "phone": party.phone, "source": "طرف حساب"})
    allowed_seller_names = {row["name"] for row in seller_rows}
    ensure_repair_issue_costs(repair)
    financial_setting = RepairFinancialSetting.current()
    items = list(repair.issue_costs.select_related("technician", "inventory_part", "assigned_by"))
    work_issue_summary = "، ".join(dict.fromkeys((item.title or "").strip() for item in items if (item.title or "").strip())) or "عیب ثبت‌نشده"
    device_model_image = _device_model_image_src(repair.device)
    technicians = responsible_technicians_for_workshop(organization)
    allowed_technicians = {str(row.id): row for row in technicians}
    existing_issue_titles = {(item.title or "").strip().casefold() for item in items}
    with public_schema_context():
        available_issue_options = list(
            PlatformCatalogItem.objects.filter(item_type="customer_issue", is_active=True)
            .order_by("category", "sort_order", "name")
            .values("id", "name", "category", "canonical_id", "canonical_key")
        )
    available_issue_options = [
        row for row in available_issue_options
        if (row["name"] or "").strip().casefold() not in existing_issue_titles
    ]

    if request.method == "POST":
        proposal_item_id = only_digits(request.POST.get("approve_technician_proposal"))
        if proposal_item_id:
            proposal = get_object_or_404(RepairIssueCost, pk=proposal_item_id, repair=repair)
            proposed = proposal.technician_proposed_status
            if proposed not in {"checking", "waiting_part", "repairing", "done", "failed"}:
                messages.error(request, "پیشنهاد وضعیت معتبر یا فعالی برای تأیید وجود ندارد.")
                return redirect("repairs:work", repair_id=repair.id)
            # The approval button belongs to the same workshop pricing form. Save
            # the manager's margin before finalizing so one click can turn the
            # technician proposal into the final workshop price.
            proposal_prefix = f"item_{proposal.id}_"
            proposal.shop_profit = normalize_money(request.POST.get(proposal_prefix + "shop_profit"))
            manager_part_sale = normalize_money(request.POST.get(proposal_prefix + "part_sale_price"))
            if manager_part_sale:
                proposal.part_profit = max(manager_part_sale - safe_money(proposal.part_buy_price), Decimal("0"))
            proposal.extra_cost = normalize_money(request.POST.get(proposal_prefix + "extra_cost")) or proposal.extra_cost
            manager_note = (request.POST.get(proposal_prefix + "note") or "").strip()
            if manager_note:
                proposal.note = manager_note
            if proposed == "done":
                repair.status, repair.repair_result, proposal.is_done = "done", "success", True
            elif proposed == "failed":
                repair.status, repair.repair_result, proposal.is_done = "done", "failed", False
            else:
                repair.status, repair.repair_result = proposed, "pending"
            proposal.technician_proposed_status = ""
            proposal.technician_proposed_note = ""
            proposal.technician_proposed_at = None
            proposal.save(update_fields=["shop_profit", "part_profit", "extra_cost", "note", "technician_proposed_status", "technician_proposed_note", "technician_proposed_at", "is_done", "updated_at"])
            target_total = sync_repair_invoice_total(repair)
            repair.save(update_fields=["status", "repair_result"])
            outsource_synced = sync_outsource_target_result(repair, repair.repair_result, target_total)
            transaction.on_commit(lambda: safe_sync_repair_observations(repair))
            if status_sms_requested(request):
                if repair.status == "done":
                    notify_ready_for_delivery(request, repair, include_price=status_sms_with_price(request))
                else:
                    queue_generic_status_sms(request, repair, include_price=status_sms_with_price(request))
            messages.success(request, "وضعیت پیشنهادی تعمیرکار توسط مدیریت تأیید و روی پرونده اعمال شد.")
            if outsource_synced:
                messages.info(request, "نتیجه واسپاری از مسیر استاندارد تعمیرگاه مقصد ثبت و برای مبدا ارسال شد.")
            elif outsource_synced is False and repair.repair_result == "success":
                messages.warning(request, "برای ارسال نتیجه موفق واسپاری، مبلغ نهایی تعمیر باید بیشتر از صفر باشد.")
            return redirect("repairs:work", repair_id=repair.id)
        if request.POST.get("action") == "add_issue":
            if repair.status in {"delivered", "returned"}:
                messages.error(request, "پرونده تحویل‌شده یا مرجوع‌شده قابل تغییر نیست؛ پذیرش تازه ایجاد کنید.")
                return redirect("repairs:work", repair_id=repair.id)
            option_id = normalize_digits(request.POST.get("new_issue_catalog_id", "")).strip()
            selected_option = next((row for row in available_issue_options if str(row["id"]) == option_id), None)
            if not selected_option:
                messages.error(request, "عیب جدید را از فهرست مخزن مرکزی انتخاب کنید.")
                return redirect("repairs:work", repair_id=repair.id)
            RepairIssueCost.objects.create(
                repair=repair,
                title=selected_option["name"],
                canonical_issue_uuid=selected_option["canonical_id"],
                canonical_issue_key=selected_option["canonical_key"] or "",
            )
            sync_repair_invoice_total(repair)
            messages.success(request, f"عیب «{selected_option['name']}» به پرونده تعمیر اضافه شد.")
            return redirect("repairs:work", repair_id=repair.id)
        if request.POST.get("action") == "add_part_seller":
            seller_name = safe_user_text(request.POST.get("seller_name"), max_length=160, multiline=False)
            seller_phone = normalize_phone(request.POST.get("seller_phone"))
            if len(seller_name) < 2:
                messages.error(request, "نام فروشنده را کامل وارد کنید.")
            elif seller_phone and not re.fullmatch(r"09\d{9}", seller_phone):
                messages.error(request, "شماره موبایل فروشنده معتبر نیست.")
            elif not organization:
                messages.error(request, "سازمان فعال تعمیرگاه پیدا نشد؛ فروشنده محلی ثبت نشد.")
            else:
                party, created = AccountParty.all_objects.get_or_create(
                    organization_id=organization.id,
                    name=seller_name,
                    defaults={"phone": seller_phone, "kind": "internal_seller", "note": "فروشنده داخلی"},
                )
                updates = []
                if seller_phone and party.phone != seller_phone:
                    party.phone = seller_phone
                    updates.append("phone")
                if party.kind != "internal_seller":
                    party.kind = "internal_seller"
                    updates.append("kind")
                if updates:
                    updates.append("updated_at")
                    party.save(update_fields=updates)
                PartSeller.objects.update_or_create(
                    organization_id=organization.id,
                    name=seller_name,
                    defaults={"phone": seller_phone, "city": getattr(organization, "city", "") or "", "province": getattr(organization, "province", "") or "", "is_active": True},
                )
                messages.success(request, "فروشنده به طرف‌حساب‌ها و فهرست فروشندگان قطعه اضافه شد.")
            return redirect("repairs:work", repair_id=repair.id)
        delete_issue_id = request.POST.get("delete_issue")
        if delete_issue_id:
            if repair.issue_costs.count() <= 1:
                messages.warning(request, "این تنها عیب پرونده است و قابل حذف نیست. برای تغییر مسیر پرونده از دکمه تغییر وضعیت/فرآیند استفاده کن یا عنوان عیب را ویرایش کن.")
                return redirect("repairs:work", repair_id=repair.id)
            issue = get_object_or_404(RepairIssueCost, id=delete_issue_id, repair=repair)
            delete_financial_transactions_safely(
                FinancialTransaction.all_objects.filter(
                    organization_id=getattr(repair, "organization_id", None),
                    repair_issue_cost=issue,
                    kind="purchase",
                )
            )
            if issue.inventory_part_id and issue.inventory_quantity:
                part = issue.inventory_part
                part.quantity = (part.quantity or Decimal("0")) + (issue.inventory_quantity or Decimal("0"))
                part.save(update_fields=["quantity", "updated_at"])
                InventoryMovement.objects.create(part=part, repair=repair, kind="return", quantity=issue.inventory_quantity, unit_price=part.avg_buy_price, note="برگشت قطعه به دلیل حذف عیب از پرونده تعمیر")
            issue.delete()
            sync_repair_invoice_total(repair)
            messages.success(request, "عیب از پرونده تعمیر حذف شد.")
            return redirect("repairs:work", repair_id=repair.id)

        action = request.POST.get("action")
        if action in {"quick_save", "quick_success"}:
            selected_technicians = {}
            for item in items:
                technician_id = normalize_digits(request.POST.get(f"item_{item.id}_quick_technician", "")).strip()
                if technician_id not in allowed_technicians:
                    messages.error(request, f"برای عیب «{item.title}» تعمیرکار مسئول را انتخاب کنید.")
                    return redirect("repairs:work", repair_id=repair.id)
                selected_technicians[item.id] = allowed_technicians[technician_id]
            for item in items:
                prefix = f"item_{item.id}_"
                # ثبت سریع جزئیات فروشنده و گردش پیچیده انبار را ساده می‌کند،
                # اما تعمیرکار مسئول همیشه ثبت می‌شود تا سابقه عملکرد ناقص نماند.
                if item.inventory_part_id:
                    apply_inventory_part_usage(item, None, Decimal("0"), repair, note="برگشت قطعه به دلیل تبدیل پرونده به ثبت سریع")
                quick_part_price = normalize_money(request.POST.get(prefix + "quick_part_price"))
                quick_shop_fee = normalize_money(request.POST.get(prefix + "quick_shop_fee"))
                quick_note = request.POST.get(prefix + "quick_note", "").strip()
                item.inventory_part = None
                item.inventory_quantity = Decimal("0")
                if quick_part_price > 0 and not item.part_name:
                    item.part_name = "قطعه مصرفی"
                item.part_quality = "none"
                item.part_buy_price = quick_part_price
                item.part_profit = Decimal("0")
                item.seller = ""
                item.payment_method = "none"
                item.technician = selected_technicians[item.id]
                item.assigned_by = request.user
                item.technician_fee = Decimal("0")
                item.shop_profit = quick_shop_fee
                item.extra_cost = Decimal("0")
                item.note = quick_note
                item.is_done = action == "quick_success"
                item.save()
                sync_issue_supplier_credit(item, repair, organization)
            total = sync_repair_invoice_total(repair)
            repair.result_note = request.POST.get("result_note", repair.result_note).strip() or "ثبت سریع نتیجه تعمیر؛ محاسبه فقط بر اساس قیمت قطعه نهایی و اجرت تعمیرگاه انجام شد."
            if action == "quick_success":
                repair.status = "done"
                repair.repair_result = "success"
                repair.issue_costs.update(is_done=True)
                repair.save(update_fields=["status", "repair_result", "result_note"])
                outsource_synced = sync_outsource_target_result(repair, "success", total)
                if request.POST.get("issue_warranty") == "on":
                    explicitly_issue_default_warranty(repair)
                transaction.on_commit(lambda: safe_sync_repair_observations(repair))
                if status_sms_requested(request):
                    notify_ready_for_delivery(request, repair, include_price=status_sms_with_price(request))
                messages.success(request, f"ثبت سریع انجام شد. مبلغ نهایی قبض {money_display(total)} تومان است.")
                if outsource_synced:
                    messages.info(request, "نتیجه موفق واسپاری برای تعمیرگاه مبدا ارسال شد.")
                elif outsource_synced is False:
                    messages.warning(request, "برای ارسال نتیجه موفق واسپاری، مبلغ نهایی تعمیر باید بیشتر از صفر باشد.")
                return redirect("repairs:proforma", repair_id=repair.id)
            if repair.status in {"received", "checking", "waiting_coordination", "waiting_part"}:
                repair.status = "repairing"
                repair.repair_result = "pending"
            repair.save(update_fields=["status", "repair_result", "result_note"])
            messages.success(request, "ثبت سریع ذخیره شد.")
            return redirect("repairs:work", repair_id=repair.id)

        for item in items:
            prefix = f"item_{item.id}_"
            requested_method = request.POST.get(prefix + "payment_method", "none")
            requested_seller = request.POST.get(prefix + "seller", "").strip()
            requested_buy_price = normalize_money(request.POST.get(prefix + "part_buy_price"))
            technician_id = normalize_digits(request.POST.get(prefix + "technician", "")).strip()
            if technician_id and technician_id not in allowed_technicians:
                messages.error(request, f"تعمیرکار انتخاب‌شده برای عیب «{item.title}» عضو فعال این تعمیرگاه نیست.")
                return redirect("repairs:work", repair_id=repair.id)
            if requested_method == "credit":
                if requested_seller not in allowed_seller_names:
                    messages.error(request, f"برای خرید نسیه عیب «{item.title}» فروشنده معتبر را انتخاب کنید.")
                    return redirect("repairs:work", repair_id=repair.id)
                if requested_buy_price <= 0:
                    messages.error(request, f"برای خرید نسیه عیب «{item.title}» مبلغ خرید قطعه باید بزرگ‌تر از صفر باشد.")
                    return redirect("repairs:work", repair_id=repair.id)

        for item in items:
            prefix = f"item_{item.id}_"
            selected_part_id = request.POST.get(prefix + "inventory_part") or None
            selected_qty = normalize_money(request.POST.get(prefix + "inventory_quantity")) or Decimal("1")
            selected_part = apply_inventory_part_usage(item, selected_part_id, selected_qty, repair)
            item.inventory_part = selected_part
            item.inventory_quantity = selected_qty if selected_part else Decimal("0")
            item.part_color = request.POST.get(prefix + "part_color", "").strip()
            item.part_name = request.POST.get(prefix + "part_name", "").strip()
            if selected_part and not item.part_name:
                item.part_name = selected_part.name
            item.part_quality = request.POST.get(prefix + "part_quality", "none")
            if selected_part and item.part_quality == "none":
                item.part_quality = quality_to_issue_quality(selected_part.quality)
            item.part_buy_price = normalize_money(request.POST.get(prefix + "part_buy_price"))
            if selected_part and not item.part_buy_price:
                item.part_buy_price = selected_part.avg_buy_price
            part_sale_price = normalize_money(request.POST.get(prefix + "part_sale_price"))
            if selected_part and not part_sale_price:
                part_sale_price = selected_part.sale_price or selected_part.avg_buy_price
            item.part_profit = max(part_sale_price - item.part_buy_price, Decimal("0"))
            seller_name = request.POST.get(prefix + "seller", "").strip()
            item.seller = seller_name if seller_name in allowed_seller_names else ""
            item.payment_method = request.POST.get(prefix + "payment_method", "none")
            technician_id = normalize_digits(request.POST.get(prefix + "technician", "")).strip()
            selected_technician = allowed_technicians.get(technician_id)
            previous_technician_id = item.technician_id
            item.technician = selected_technician
            if selected_technician:
                if previous_technician_id != selected_technician.id or not item.assigned_by_id:
                    item.assigned_by = request.user
            else:
                item.assigned_by = None
            item.technician_fee = normalize_money(request.POST.get(prefix + "technician_fee"))
            item.shop_profit = normalize_money(request.POST.get(prefix + "shop_profit"))
            item.extra_cost = normalize_money(request.POST.get(prefix + "extra_cost"))
            item.note = request.POST.get(prefix + "note", "").strip()
            item.save()
            sync_issue_supplier_credit(item, repair, organization)

        total = sync_repair_invoice_total(repair)
        action = request.POST.get("action")
        repair.result_note = request.POST.get("result_note", repair.result_note).strip()
        if action == "waiting_part":
            messages.info(request, "برای رفتن به وضعیت منتظر قطعه، ابتدا فرم قطعه موردنیاز را کامل کن.")
            return redirect("repairs:waiting_part", repair_id=repair.id)
        elif action == "waiting_coordination":
            repair.status = "waiting_coordination"
            repair.repair_result = "pending"
        elif action == "success":
            repair.status = "done"
            repair.repair_result = "success"
            repair.issue_costs.update(is_done=True)
        elif action in {"failed", "no_action"}:
            # نتیجه ناموفق/بدون اقدام باید همراه تعمیرکار مسئول ثبت شود تا
            # در سوابق حرفه‌ای او قابل گزارش باشد.
            repair.save(update_fields=["result_note"])
            return redirect("repairs:outcome", repair_id=repair.id, result=action)
        elif repair.status in {"received", "checking", "waiting_coordination", "waiting_part"}:
            repair.status = "repairing"
            repair.repair_result = "pending"
        repair.save(update_fields=["status", "repair_result", "result_note"])
        if action == "success":
            outsource_synced = sync_outsource_target_result(repair, "success", total)
            if request.POST.get("issue_warranty") == "on":
                explicitly_issue_default_warranty(repair)
            if status_sms_requested(request):
                notify_ready_for_delivery(request, repair, include_price=status_sms_with_price(request))
            if outsource_synced:
                messages.info(request, "نتیجه موفق واسپاری برای تعمیرگاه مبدا ارسال شد.")
            elif outsource_synced is False:
                messages.warning(request, "برای ارسال نتیجه موفق واسپاری، مبلغ نهایی تعمیر باید بیشتر از صفر باشد.")
            transaction.on_commit(lambda: safe_sync_repair_observations(repair))
            return redirect("repairs:proforma", repair_id=repair.id)
        if action == "waiting_coordination" and status_sms_requested(request):
            queue_generic_status_sms(request, repair, include_price=status_sms_with_price(request))
        return redirect("repairs:work", repair_id=repair.id)

    for item in items:
        item.inventory_quantity_display = money_display(item.inventory_quantity) if item.inventory_quantity else "1"
        if financial_setting.part_profit_mode == "percent":
            if item.part_buy_price:
                item.part_profit_input = (item.part_profit * Decimal("100") / item.part_buy_price).quantize(Decimal("0.01"))
            else:
                item.part_profit_input = financial_setting.default_part_profit_percent
        else:
            item.part_profit_input = item.part_profit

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
        "repairs/work.html",
        {
            "repair": repair,
            "work_issue_summary": work_issue_summary,
            "device_model_image": device_model_image,
            "outsource_origin_job": outsource_target_job_for_repair(repair),
            "items": items,
            "totals": totals,
            "technicians": technicians,
            "default_technician_id": getattr(owner_technician, "id", None),
            "sellers": seller_rows,
            "financial_setting": financial_setting,
            "part_quality_choices": RepairIssueCost.PART_QUALITY,
            "payment_method_choices": RepairIssueCost.PAYMENT_METHOD,
            "available_issue_options": available_issue_options,
            "inventory_parts": InventoryPart.objects.filter(is_active=True).select_related("master_item").order_by("master_item__name", "legacy_name"),
        },
    )

def repair_receipt_print(request, repair_id):
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"),
        pk=repair_id,
    )
    invoice = Invoice.objects.filter(repair=repair).first()
    customer_request = CustomerRepairRequest.objects.filter(repair=repair).first()
    workshop = WorkshopProfile.current()
    meta = repair_problem_meta(repair)
    created_local = timezone.localtime(repair.created_at)
    estimate = normalize_money(meta.get("حداقل هزینه تقریبی تعمیر", "0"))
    if not estimate:
        estimate = safe_money(getattr(repair, "estimated_customer_cost", Decimal("0")))
    deposit = normalize_money(meta.get("مبلغ بیعانه", "0"))
    discount = Decimal("0")
    if invoice:
        estimate = estimate or safe_money(invoice.total_cost)
        deposit = deposit or safe_money(getattr(invoice, "deposit_amount", Decimal("0")))
        discount = safe_money(getattr(invoice, "discount_amount", Decimal("0")))
    rules_text = (getattr(workshop, "acceptance_rules", "") or workshop.warranty_terms or "").strip()
    if rules_text:
        rules = [item.strip() for item in re.split(r"[\n]+", rules_text) if item.strip()]
    else:
        rules = [
            "تعمیرکار در قبال عیبی جز ایراد ثبت‌شده در رسید، تعهدی ندارد.",
            "تعمیرکار موظف است قطعه مورد تایید شده را تعمیر یا تعویض کند.",
            "باز کردن گوشی بدون هماهنگی مجاز نیست مگر در موارد فنی ضروری.",
            "در صورت انصراف مشتری از تعمیر، هزینه بررسی و باز و بست دریافت می‌شود.",
            "تعمیرکار در قبال اطلاعات دستگاه، برنامه‌ها و بکاپ مسئولیتی ندارد.",
            "لوازم همراه فقط موارد ثبت‌شده در قبض تحویل گرفته شده است.",
            "پس از اعلام آماده تحویل، مشتری موظف است در زمان مقرر مراجعه کند.",
            "گارانتی فقط شامل همان تعمیر انجام‌شده است و شامل ضربه، آب‌خوردگی یا دستکاری بعدی نیست.",
            "در صورت پرداخت بیعانه، مبلغ در تسویه نهایی لحاظ می‌شود.",
            "هزینه قطعات، اجرت و خدمات پس از تایید مشتری قابل مطالبه است.",
            "رسید پذیرش بدون شماره قبض معتبر نیست.",
            "برای پیگیری، ارائه شماره قبض یا شماره موبایل الزامی است.",
            "مسئولیت اعلام رمز صحیح یا باز بودن قفل دستگاه با مشتری است.",
            "دستگاه‌هایی که ظرف مدت طولانی تحویل گرفته نشوند مشمول هزینه نگهداری می‌شوند.",
            "سطح تعمیر، سطح توافق‌شده بین پذیرش و مشتری است.",
            "مرجع رسیدگی به شکایات، مدیریت تعمیرگاه است.",
        ]
    context = {
        "repair": repair,
        "workshop": workshop,
        "meta": meta,
        "accepted_date": meta.get("تاریخ پذیرش") or format_jalali_date(created_local),
        "accepted_time": f"{created_local.hour:02d}:{created_local.minute:02d}".translate(EN_TO_PERSIAN_DIGITS),
        "delivery_date": meta.get("تاریخ تحویل تقریبی") or "-",
        "delivery_time": meta.get("زمان تحویل تقریبی") or "-",
        "reported_issue": meta.get("عیب اعلام شده") or "-",
        "appearance": meta.get("وضعیت ظاهری") or "-",
        "accessories": meta.get("لوازم جانبی") or "ندارد",
        "warranty": meta.get("ضمانت بعد از تعمیر") or "ندارد",
        "receipt_type": meta.get("نوع قبض") or "پذیرش",
        "estimate_display": money_display(estimate),
        "deposit_display": money_display(deposit),
        "discount_display": money_display(discount),
        "payable_display": money_display(max_zero(deposit)),
        "rules": rules[:16],
        "online_link": customer_review_url(request, repair),
        "customer_request": customer_request,
    }
    return render(request, "repairs/receipt_print.html", context)


@login_required(login_url="/login/")
@require_GET
def repair_sales_invoice(request, repair_id):
    """Render the final customer-facing sales invoice for a delivered repair.

    The accounting ``Invoice`` remains the single source of truth.  This view
    deliberately creates no second financial document, so printing a copy can
    never duplicate revenue, receipts, or customer debt.
    """
    repair = get_object_or_404(
        Repair.objects.select_related("organization", "device", "device__customer"),
        pk=repair_id,
        status="delivered",
        repair_result="success",
    )
    invoice = get_object_or_404(Invoice.objects.select_related("repair"), repair=repair)
    warranty = RepairWarranty.objects.filter(repair=repair).select_related("plan").first()
    issue_costs = list(
        RepairIssueCost.objects.filter(repair=repair)
        .select_related("technician")
        .order_by("id")
    )
    invoice_rows = []
    for item in issue_costs:
        part_amount = safe_money(item.part_price)
        row_total = safe_money(
            item.net_price_snapshot
            if item.net_price_snapshot is not None
            else item.repair_cost
        )
        service_amount = max_zero(row_total - part_amount)
        invoice_rows.append({
            "description": item.title,
            "part_name": item.part_name,
            "part_quality": item.get_part_quality_display() if item.part_name else "",
            "part_amount": part_amount,
            "service_amount": service_amount,
            "total": row_total,
        })

    if not invoice_rows:
        invoice_rows.append({
            "description": repair_problem_meta(repair).get("عیب اعلام شده") or repair.problem or "خدمات تعمیر دستگاه",
            "part_name": "",
            "part_quality": "",
            "part_amount": Decimal("0"),
            "service_amount": safe_money(invoice.total_cost),
            "total": safe_money(invoice.total_cost),
        })

    amounts = invoice_amounts(invoice, repair)
    workshop = WorkshopProfile.for_organization(repair.organization)
    delivered_at = timezone.localtime(repair.delivered_at or repair.updated_at)
    recipient_name = repair.device.customer.name
    if repair.delivery_recipient_type == "proxy":
        recipient_name = " ".join(
            value for value in (
                repair.delivery_recipient_first_name,
                repair.delivery_recipient_last_name,
            ) if value
        ) or recipient_name

    return render(request, "repairs/sales_invoice_print.html", {
        "repair": repair,
        "invoice": invoice,
        "warranty": warranty,
        "invoice_rows": invoice_rows,
        "workshop": workshop,
        "amounts": amounts,
        "received_total": amounts["deposit"] + amounts["paid"],
        "net_total": max_zero(amounts["total"] - amounts["discount"]),
        "invoice_number": f"IF-{repair.code or repair.id}",
        "issued_date": format_jalali_date(delivered_at),
        "issued_time": f"{delivered_at.hour:02d}:{delivered_at.minute:02d}".translate(EN_TO_PERSIAN_DIGITS),
        "recipient_name": recipient_name,
        "online_link": customer_review_url(request, repair),
        "auto_print": request.GET.get("print") == "1",
    })

def system_settings(request):
    setting = RepairFinancialSetting.current()
    organization = getattr(request, "organization", None)
    workshop = WorkshopProfile.for_organization(organization) if organization else WorkshopProfile.current()
    if request.method == "POST":
        workshop.acceptance_rules = normalize_digits(request.POST.get("acceptance_rules", "")).strip()
        workshop.warranty_terms = normalize_digits(request.POST.get("warranty_terms", "")).strip()
        workshop.default_delivery_note = normalize_digits(request.POST.get("default_delivery_note", "")).strip()
        workshop.invoice_footer = normalize_digits(request.POST.get("invoice_footer", "")).strip()
        workshop.courier_enabled = request.POST.get("courier_enabled") == "on"
        workshop.courier_fee = normalize_money(request.POST.get("courier_fee"))
        workshop.courier_fee_policy = request.POST.get("courier_fee_policy", "customer") if request.POST.get("courier_fee_policy") in {"customer", "workshop_free"} else "customer"
        workshop.courier_fee_customer_can_choose = False
        workshop.courier_terms = normalize_digits(request.POST.get("courier_terms", workshop.courier_terms or "")).strip()
        try:
            workshop.return_grace_days = max(0, int(only_digits(request.POST.get("return_grace_days", "7")) or 0))
        except ValueError:
            workshop.return_grace_days = 7
        workshop.save()

        messages.success(request, "تنظیمات سیستم و پیک ذخیره شد.")
        return redirect("repairs:settings")

    return render(
        request,
        "settings.html",
        {
            "setting": setting,
            "workshop": workshop,
        },
    )

__all__ = ['dashboard', 'repair_list', 'repair_detail', 'repair_set_status', 'repair_delivery_otp', 'map_reverse_geocode', 'map_forward_geocode', 'queue_customer_survey_after_delivery', 'repair_deliver', '_dispatch_courier_for_request', 'repair_dispatch_courier', 'repair_start', 'repair_change_flow', 'repair_return', 'repair_outcome', 'repair_waiting_coordination', '_supplier_party_for_issue', 'sync_issue_supplier_credit', 'repair_work', 'repair_receipt_print', 'system_settings', 'normalize_online_tracking_search_code']
