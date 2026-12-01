"""Cross-workshop repair outsourcing without cross-tenant membership leakage."""

from decimal import Decimal
import re

from django.db import IntegrityError

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from saas.models import AccountProfile, Organization, WorkshopOutsourceIssue, WorkshopOutsourceJob, WorkshopOutsourcePartner
from billing.models import BankAccount, CardReader, CashBox
from customers.models import Customer
from devices.models import Device
from billing.services.outsource import post_outsource_financial_entries, post_outsource_settlement, validate_outsource_settlement_account
from saas.services import operational_schema_for_organization, public_schema_context, tenant_schema_context

from .models import Repair, RepairIssueCost
from .security import panel_capabilities_for_user
from .repair_services import queue_sms_from_template
from .view_support import ensure_repair_issue_costs, normalize_money, sync_repair_invoice_total
from saas.analytics.observations import safe_sync_repair_observations

User = get_user_model()


def _masked_device_identifier(device):
    """Only expose a short suffix to the partner workshop."""
    serial = str(getattr(device, "serial_number", "") or "").strip()
    imei = str(getattr(device, "imei", "") or "").strip()
    raw = serial or imei
    if not raw:
        return ""
    suffix = raw[-6:] if len(raw) > 6 else raw
    return f"{'SN' if serial else 'IMEI'}:***{suffix}"[:20]


def _redact_shared_text(value, *, max_length=3000):
    return WorkshopOutsourceJob._redact_shared_text(value, max_length=max_length)


def _masked_stored_identifier(value):
    raw = str(value or "").strip()
    if not raw:
        return ""
    prefix = "SN" if raw.upper().startswith("SN") else "IMEI"
    digits = "".join(re.findall(r"\d", raw))
    return f"{prefix}:***{digits[-6:]}"[:20] if digits else ""


def _sanitize_job_for_display(job):
    """Protect historical rows too; old jobs may contain pre-hardening snapshots."""
    job.customer_name = "مشتری تعمیرگاه مبدا"
    job.customer_phone = ""
    job.device_imei = _masked_stored_identifier(job.device_imei)
    job.reported_issue = WorkshopOutsourceJob._technical_summary(job.reported_issue)
    job.source_note = _redact_shared_text(job.source_note, max_length=2000)
    job.target_note = _redact_shared_text(job.target_note, max_length=3000)
    return job


def _outsource_technical_summary(repair, issue_title):
    """Share the selected defect plus harmless technical context, never the intake blob."""
    rows = [f"عیب اعلام شده: {_redact_shared_text(issue_title, max_length=200)}"]
    allowed = {"وضعیت ظاهری", "لوازم جانبی"}
    for raw_line in str(getattr(repair, "problem", "") or "").splitlines():
        label, separator, value = raw_line.partition(":")
        label = label.strip()
        if separator and label in allowed and value.strip():
            safe_value = _redact_shared_text(value, max_length=500)
            if safe_value:
                rows.append(f"{label}: {safe_value}")
    return "\n".join(rows)[:3000]


def _outsource_final_repair_state(target_result, unresolved_issue_exists):
    """A remote outcome closes only its selected issue, not the whole receipt."""
    if target_result == "success" and not unresolved_issue_exists:
        return "done", "success"
    return "repairing", "pending"


def _outsource_issue_title(job):
    for line in str(getattr(job, "reported_issue", "") or "").splitlines():
        label, separator, value = line.partition(":")
        if separator and label.strip() in {"عیب اعلام شده", "عیب‌های اعلام‌شده", "عیب واسپاری‌شده"} and value.strip():
            return value.strip()[:500]
    return "تعمیر واسپاری‌شده"


def _sms_mobile(value):
    digits = str(value or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    digits = re.sub(r"\D", "", digits)
    if digits.startswith("98") and len(digits) == 12:
        digits = "0" + digits[2:]
    elif digits.startswith("9") and len(digits) == 10:
        digits = "0" + digits
    return digits if re.fullmatch(r"09\d{9}", digits) else ""


def _selected_issue_ids(values):
    values = list(values or [])
    if not values or any(not str(value).isdigit() for value in values):
        raise ValidationError("حداقل یک عیب معتبر را برای واسپاری انتخاب کنید.")
    return list(dict.fromkeys(int(value) for value in values))


def _outsource_result_summary(issue_items):
    """Aggregate defect outcomes without losing their individual records."""
    results = [item.target_result for item in issue_items]
    total = sum((Decimal(item.target_cost_toman or 0) for item in issue_items if item.target_result == "success"), Decimal("0"))
    if not results or any(not result for result in results):
        return "", total
    unique = set(results)
    if len(unique) == 1:
        return results[0], total
    return "partial", total


def _create_target_repair(job, target_organization, customer_id=None):
    """Create a local repair with the source workshop as the colleague party.

    Personal customer details never cross tenant boundaries; only the source
    workshop identity and the redacted technical snapshot are used.
    """
    from saas.services import operational_schema_for_organization, tenant_schema_context

    source_name = (job.source_organization.name or "تعمیرگاه همکار").strip()[:200]
    target_schema = job.target_schema_name or operational_schema_for_organization(target_organization)
    if not target_schema:
        raise ValidationError("فضای کاری تعمیرگاه مقصد برای ایجاد پرونده تعمیر مشخص نیست.")
    with public_schema_context():
        issue_items = list(WorkshopOutsourceIssue.objects.filter(job_id=job.pk).order_by("id"))
    if not issue_items:
        # Compatibility for jobs created before per-defect tracking.
        issue_items = [None]
    target_issue_map = {}
    with tenant_schema_context(target_schema):
        customer = Customer.all_objects.select_for_update().filter(
            organization_id=target_organization.pk,
            external_organization_id=job.source_organization_id,
        ).first()
        if customer_id:
            selected_customer = Customer.all_objects.filter(
                pk=customer_id, organization_id=target_organization.pk
            ).first()
            if not selected_customer:
                raise ValidationError("مشتری انتخاب‌شده متعلق به تعمیرگاه مقصد نیست.")
            if customer and customer.pk != selected_customer.pk:
                raise ValidationError("این تعمیرگاه مبدا قبلاً به یک مشتری همکار متصل شده؛ همان مشتری را انتخاب کنید.")
            customer = selected_customer
        if not customer:
            source_phone = _sms_mobile(job.source_organization.phone)
            if source_phone and Customer.all_objects.filter(
                organization_id=target_organization.pk, phone=source_phone
            ).exists():
                raise ValidationError("مشتری‌ای با شماره تعمیرگاه مبدا از قبل ثبت شده است؛ همان مشتری را انتخاب کنید.")
            try:
                with transaction.atomic():
                    customer = Customer.all_objects.create(
                        organization_id=target_organization.pk,
                        external_organization_id=job.source_organization_id,
                        name=source_name,
                        phone=source_phone,
                        is_colleague=True,
                        province=(job.source_organization.province or "")[:80],
                        city=(job.source_organization.city or "")[:80],
                        address=job.source_organization.address or "",
                        source="colleague",
                        note=f"همکار واسپاری از تعمیرگاه {source_name}؛ قبض مبدا {job.source_repair_code}. اطلاعات مشتری نهایی منتقل نشده است.",
                    )
            except IntegrityError:
                customer = Customer.all_objects.filter(
                    organization_id=target_organization.pk,
                    external_organization_id=job.source_organization_id,
                ).first()
                if not customer:
                    raise ValidationError("ثبت همکار واسپاری با اطلاعات موجود تداخل دارد؛ مشتری مقصد را انتخاب کنید.")
        else:
            if customer.external_organization_id not in (None, job.source_organization_id):
                raise ValidationError("این مشتری از قبل به تعمیرگاه مبدا دیگری متصل است.")
            customer.external_organization_id = job.source_organization_id
            customer.is_colleague = True
            customer.source = "colleague"
            try:
                with transaction.atomic():
                    customer.save(update_fields=["external_organization_id", "is_colleague", "source", "updated_at"])
            except IntegrityError:
                raise ValidationError("این تعمیرگاه مبدا هم‌زمان به مشتری دیگری متصل شده؛ صفحه را تازه‌سازی کنید.")
        device = Device.all_objects.create(
            organization_id=target_organization.pk,
            customer=customer,
            device_type="موبایل",
            brand=(job.device_brand or "نامشخص")[:100],
            model=(job.device_model or "نامشخص")[:100],
            imei="",
            serial_number="",
        )
        technical_note = (job.reported_issue or "شرح فنی ثبت نشده است.").strip()
        technical_note += f"\nمنبع پرونده: واسپاری از {source_name} · قبض مبدا {job.source_repair_code}"
        repair = Repair.all_objects.create(
            organization_id=target_organization.pk,
            device=device,
            problem=technical_note[:12000],
            status="repairing",
            repair_result="pending",
            result_note=f"پذیرش واسپاری‌شده از {source_name}",
        )
        for item in issue_items:
            title = item.title if item else _outsource_issue_title(job)
            target_issue = RepairIssueCost.all_objects.create(
                organization_id=target_organization.pk,
                repair=repair,
                title=title[:200],
                note=f"عیب مستقل واسپاری از قبض {job.source_repair_code}",
            )
            if item:
                target_issue_map[item.pk] = target_issue.pk
    return repair.pk, target_issue_map


def _workshop_context(request):
    organization = getattr(request, "organization", None)
    if not organization or getattr(organization, "organization_type", "") != Organization.TYPE_WORKSHOP:
        raise Http404("تعمیرگاه فعال پیدا نشد.")
    caps = panel_capabilities_for_user(request.user)
    if not (request.user.is_superuser or caps.get("repairs")):
        raise Http404("دسترسی تعمیرات فعال نیست.")
    return organization, caps


def _can_manage(request, caps):
    return bool(request.user.is_superuser or caps.get("role") in {"admin", "manager"})


def _job_access(job, organization_id):
    """Allow a workshop to open only outsource jobs it owns as source or target."""
    return job.source_organization_id == organization_id, job.target_organization_id == organization_id


@login_required(login_url="/login/")
@require_http_methods(["GET", "POST"])
def outsource_hub(request):
    organization, caps = _workshop_context(request)
    can_manage = _can_manage(request, caps)

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if not can_manage:
            messages.error(request, "مدیریت واسپاری فقط برای مالک یا مدیر تعمیرگاه فعال است.")
            return redirect("repairs:outsource_hub")

        if action == "invite_partner":
            username = (request.POST.get("username") or "").strip()
            if not username:
                messages.error(request, "نام کاربری مالک تعمیرگاه مقصد را وارد کنید.")
                return redirect("repairs:outsource_hub")
            with public_schema_context(), transaction.atomic():
                target_user = User.objects.filter(username__iexact=username, is_active=True, is_superuser=False).first()
                target_profile = AccountProfile.objects.filter(
                    user=target_user, public_role="workshop_owner", status="active"
                ).first() if target_user else None
                target_org = Organization.objects.filter(
                    owner=target_user,
                    organization_type=Organization.TYPE_WORKSHOP,
                    status__in=["trial", "active"],
                ).first() if target_profile else None
                if not target_org:
                    messages.error(request, "این نام کاربری متعلق به مالک یک تعمیرگاه فعال نیست.")
                    return redirect("repairs:outsource_hub")
                if target_org.pk == organization.pk:
                    messages.error(request, "تعمیرگاه نمی‌تواند خودش را به‌عنوان همکار واسپاری دعوت کند.")
                    return redirect("repairs:outsource_hub")
                partner, created = WorkshopOutsourcePartner.objects.update_or_create(
                    source_organization_id=organization.pk,
                    target_organization_id=target_org.pk,
                    defaults={
                        "status": "pending",
                        "invited_by": request.user,
                        "responded_by": None,
                        "responded_at": None,
                    },
                )
            messages.success(request, f"دعوت همکاری واسپاری برای «{target_org.name}» ارسال شد.")
            return redirect("repairs:outsource_hub")

        partner_id = request.POST.get("partner_id")
        with public_schema_context():
            partner = get_object_or_404(
                WorkshopOutsourcePartner,
                pk=partner_id,
                target_organization_id=organization.pk,
            )
            if action == "accept_partner":
                partner.status = "active"
                partner.responded_by = request.user
                partner.responded_at = timezone.now()
                partner.save(update_fields=["status", "responded_by", "responded_at", "updated_at"])
                messages.success(request, f"همکاری با «{partner.source_organization.name}» فعال شد.")
            elif action == "reject_partner":
                partner.status = "rejected"
                partner.responded_by = request.user
                partner.responded_at = timezone.now()
                partner.save(update_fields=["status", "responded_by", "responded_at", "updated_at"])
                messages.info(request, "دعوت همکاری رد شد.")
        return redirect("repairs:outsource_hub")

    tab = (request.GET.get("tab") or "incoming").strip()
    if tab not in {"incoming", "outgoing", "partners"}:
        tab = "incoming"
    query = (request.GET.get("q") or "").strip()[:100]
    status_filter = (request.GET.get("status") or "").strip()
    allowed_statuses = {"sent", "working", "ready", "finalized"}
    if status_filter not in allowed_statuses:
        status_filter = ""
    with public_schema_context():
        incoming_qs = (
            WorkshopOutsourceJob.objects.select_related("source_organization", "target_organization")
            .filter(target_organization_id=organization.pk)
            .exclude(status="cancelled")
        )
        outgoing_qs = (
            WorkshopOutsourceJob.objects.select_related("source_organization", "target_organization")
            .filter(source_organization_id=organization.pk)
            .exclude(status="cancelled")
        )
        if query:
            predicate = (
                Q(source_repair_code__icontains=query)
                | Q(device_brand__icontains=query)
                | Q(device_model__icontains=query)
                | Q(reported_issue__icontains=query)
                | Q(source_organization__name__icontains=query)
                | Q(target_organization__name__icontains=query)
            )
            incoming_qs = incoming_qs.filter(predicate)
            outgoing_qs = outgoing_qs.filter(predicate)
        if status_filter:
            incoming_qs = incoming_qs.filter(status=status_filter)
            outgoing_qs = outgoing_qs.filter(status=status_filter)
        incoming_total = incoming_qs.count()
        outgoing_total = outgoing_qs.count()
        selected_jobs = incoming_qs if tab == "incoming" else outgoing_qs
        jobs_page = Paginator(selected_jobs.order_by("-updated_at", "-id"), 24).get_page(request.GET.get("page"))
        incoming = jobs_page.object_list if tab == "incoming" else []
        outgoing = jobs_page.object_list if tab == "outgoing" else []
        invitations = list(
            WorkshopOutsourcePartner.objects.select_related("source_organization", "source_organization__owner")
            .filter(target_organization_id=organization.pk, status="pending")[:50]
        )
        active_partners = list(
            WorkshopOutsourcePartner.objects.select_related("target_organization", "target_organization__owner")
            .filter(source_organization_id=organization.pk, status="active")[:100]
        )
        sent_partners = list(
            WorkshopOutsourcePartner.objects.select_related("target_organization", "target_organization__owner")
            .filter(source_organization_id=organization.pk).exclude(status="active")[:100]
        )
    incoming = [_sanitize_job_for_display(job) for job in incoming]
    outgoing = [_sanitize_job_for_display(job) for job in outgoing]
    return render(request, "repairs/outsource_hub.html", {
        "tab": tab,
        "incoming_jobs": incoming,
        "outgoing_jobs": outgoing,
        "incoming_total": incoming_total,
        "outgoing_total": outgoing_total,
        "jobs_page": jobs_page,
        "query": query,
        "status_filter": status_filter,
        "partner_invitations": invitations,
        "active_partners": active_partners,
        "sent_partners": sent_partners,
        "can_manage_outsource": can_manage,
    })


@login_required(login_url="/login/")
@require_http_methods(["GET", "POST"])
def repair_outsource(request, repair_id):
    organization, caps = _workshop_context(request)
    if not _can_manage(request, caps):
        messages.error(request, "ثبت واسپاری فقط برای مالک یا مدیر تعمیرگاه فعال است.")
        return redirect("repairs:change_flow", repair_id=repair_id)
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"), pk=repair_id
    )
    if repair.status in {"done", "delivered"}:
        messages.error(request, "پرونده آماده تحویل یا تحویل‌شده قابل واسپاری نیست.")
        return redirect("repairs:detail", repair_id=repair.id)

    # Materialize the canonical issue rows once; any non-empty subset can be
    # delegated while the remaining defects stay with the source workshop.
    ensure_repair_issue_costs(repair)
    issue_choices = list(repair.issue_costs.filter(is_done=False).order_by("id"))
    if not issue_choices:
        messages.error(request, "برای این پذیرش عیبِ باز و قابل واسپاری پیدا نشد.")
        return redirect("repairs:detail", repair_id=repair.id)

    with public_schema_context():
        partners = list(
            WorkshopOutsourcePartner.objects.select_related("target_organization", "target_organization__owner")
            .filter(source_organization_id=organization.pk, status="active")
            .order_by("target_organization__name")
        )
        existing = WorkshopOutsourceJob.objects.filter(
            source_organization_id=organization.pk,
            source_repair_id=repair.id,
        ).exclude(status="cancelled").first()

    if request.method == "POST":
        if existing:
            messages.warning(request, "این پذیرش یک واسپاری فعال یا نهایی‌شده دارد.")
            return redirect("repairs:outsource_job", job_id=existing.id)
        partner_id = (request.POST.get("partner_id") or "").strip()
        issue_ids_raw = request.POST.getlist("issue_cost_ids")
        if not issue_ids_raw and request.POST.get("issue_cost_id"):
            issue_ids_raw = [request.POST.get("issue_cost_id")]
        note = _redact_shared_text((request.POST.get("note") or "").strip(), max_length=2000)
        if not partner_id.isdigit():
            messages.error(request, "یک تعمیرگاه همکار فعال را انتخاب کنید.")
            return redirect("repairs:repair_outsource", repair_id=repair.id)
        try:
            issue_ids = _selected_issue_ids(issue_ids_raw)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect("repairs:repair_outsource", repair_id=repair.id)

        try:
            with transaction.atomic():
                locked_repair = Repair.objects.select_for_update().select_related("device").get(
                    pk=repair.id, organization_id=organization.pk
                )
                if locked_repair.status in {"done", "delivered"}:
                    messages.error(request, "وضعیت پرونده تغییر کرده و دیگر قابل واسپاری نیست.")
                    return redirect("repairs:detail", repair_id=repair.id)
                ensure_repair_issue_costs(locked_repair)
                selected_issues = list(RepairIssueCost.objects.select_for_update().filter(
                    pk__in=issue_ids, repair=locked_repair, organization_id=organization.pk, is_done=False
                ).order_by("id"))
                if len(selected_issues) != len(issue_ids):
                    messages.error(request, "یک یا چند عیب قبلاً تکمیل شده یا به این پذیرش تعلق ندارد؛ صفحه را تازه کنید.")
                    return redirect("repairs:repair_outsource", repair_id=repair.id)
                issue_titles = [row.title for row in selected_issues]
                issue_summary = "، ".join(issue_titles)
                with public_schema_context():
                    concurrent = WorkshopOutsourceJob.objects.select_for_update().filter(
                        source_organization_id=organization.pk,
                        source_repair_id=locked_repair.id,
                    ).exclude(status="cancelled").first()
                    if concurrent:
                        messages.warning(request, "برای این پذیرش واسپاری دیگری ثبت شده است.")
                        return redirect("repairs:outsource_job", job_id=concurrent.id)
                    partner = WorkshopOutsourcePartner.objects.select_for_update().select_related(
                        "target_organization"
                    ).filter(
                        pk=int(partner_id), source_organization_id=organization.pk, status="active"
                    ).first()
                    if not partner:
                        messages.error(request, "همکاری انتخاب‌شده دیگر فعال نیست.")
                        return redirect("repairs:repair_outsource", repair_id=repair.id)
                    target_org = partner.target_organization
                    owner_phone = AccountProfile.objects.filter(user_id=target_org.owner_id).values_list("phone", flat=True).first() if target_org.owner_id else ""
                    target_phone = _sms_mobile(target_org.phone) or _sms_mobile(owner_phone)
                    if not target_phone:
                        raise ValidationError("شماره همراه معتبر تعمیرگاه مقصد ثبت نشده است؛ پیش از واسپاری، شماره تماس تعمیرگاه را اصلاح کنید.")
                    source_schema = operational_schema_for_organization(organization) or organization.schema_name
                    target_schema = operational_schema_for_organization(target_org) or target_org.schema_name
                    job = WorkshopOutsourceJob.objects.create(
                        source_organization_id=organization.pk,
                        target_organization_id=target_org.pk,
                        source_schema_name=source_schema or "",
                        target_schema_name=target_schema or "",
                        source_repair_id=locked_repair.id,
                        source_repair_code=locked_repair.code or str(locked_repair.id),
                        source_issue_cost_id=selected_issues[0].pk,
                        source_issue_cost_ids=issue_ids,
                        customer_name="مشتری تعمیرگاه مبدا",
                        customer_phone="",
                        device_brand=locked_repair.device.brand,
                        device_model=locked_repair.device.model,
                        device_imei=_masked_device_identifier(locked_repair.device),
                        reported_issue=_outsource_technical_summary(locked_repair, issue_summary),
                        source_note=note,
                        target_note="",
                        created_by=request.user,
                        status="sent",
                    )
                    WorkshopOutsourceIssue.objects.bulk_create([
                        WorkshopOutsourceIssue(
                            job=job,
                            source_issue_cost_id=row.pk,
                            title=_redact_shared_text(row.title or "عیب ثبت‌شده", max_length=200),
                        )
                        for row in selected_issues
                    ])
                locked_repair.status = "outsourced"
                locked_repair.repair_result = "pending"
                locked_repair.result_note = f"واگذاری عیب‌های «{issue_summary}» به {target_org.name}"
                locked_repair.save(update_fields=["status", "repair_result", "result_note"])
                sms = queue_sms_from_template(
                    request,
                    locked_repair,
                    "outsource_referred",
                    kind="custom_sms",
                    recipient=target_phone,
                    force=True,
                    required=True,
                    context_extra={
                        "colleague_name": target_org.name,
                        "short_link": request.build_absolute_uri(reverse("repairs:outsource_hub") + "?tab=incoming"),
                    },
                )
                if sms is None:
                    raise ValidationError("پیامک واسپاری ثبت نشد؛ فعال‌بودن پترن outsource_referred و تنظیم ارسال پیامک را در سوپرادمین بررسی کنید. هیچ واسپاری ثبت نشد.")
                transaction.on_commit(lambda: safe_sync_repair_observations(locked_repair))
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect("repairs:repair_outsource", repair_id=repair.id)
        except IntegrityError:
            with public_schema_context():
                concurrent = WorkshopOutsourceJob.objects.filter(
                    source_organization_id=organization.pk,
                    source_repair_id=repair.id,
                ).exclude(status="cancelled").first()
            if concurrent:
                messages.warning(request, "واگذاری هم‌زمان دیگری ثبت شد؛ از ثبت تکراری جلوگیری شد.")
                return redirect("repairs:outsource_job", job_id=concurrent.id)
            raise
        messages.success(request, f"{len(issue_ids)} عیب از قبض {repair.code} به «{target_org.name}» واگذار شد و پیامک اطلاع‌رسانی در صف ارسال قرار گرفت؛ سایر عیب‌ها در پرونده مبدأ می‌مانند.")
        return redirect("repairs:outsource_job", job_id=job.id)

    return render(request, "repairs/outsource_repair.html", {
        "repair": repair,
        "partners": partners,
        "issue_choices": issue_choices,
        "existing_job": existing,
    })


@login_required(login_url="/login/")
@require_http_methods(["GET", "POST"])
def outsource_job(request, job_id):
    organization, caps = _workshop_context(request)
    can_manage = _can_manage(request, caps)
    with public_schema_context():
        job = get_object_or_404(
            WorkshopOutsourceJob.objects.select_related("source_organization", "target_organization"), pk=job_id
        )
        is_source, is_target = _job_access(job, organization.pk)
        if not (is_source or is_target):
            raise Http404("این واسپاری متعلق به تعمیرگاه شما نیست.")
        # Historical shared rows created before privacy hardening are redacted
        # for every role before reaching the template.
        job = _sanitize_job_for_display(job)

    if request.method == "POST":
        if not can_manage:
            messages.error(request, "ثبت نتیجه واسپاری فقط برای مالک یا مدیر تعمیرگاه فعال است.")
            return redirect("repairs:outsource_job", job_id=job.id)
        action = (request.POST.get("action") or "").strip()

        if is_target and action in {"start", "ready"}:
            with public_schema_context(), transaction.atomic():
                locked = WorkshopOutsourceJob.objects.select_for_update().get(pk=job.id)
                if locked.target_organization_id != organization.pk:
                    raise Http404("این واسپاری برای تعمیرگاه شما نیست.")
                if action == "start":
                    if locked.status != "sent":
                        messages.info(request, "وضعیت واسپاری قبلاً تغییر کرده است.")
                    else:
                        target_repair_id = locked.target_repair_id
                        target_issue_map = {}
                        if not target_repair_id:
                            customer_id = (request.POST.get("customer_id") or "").strip()
                            if customer_id and not customer_id.isdigit():
                                messages.error(request, "مشتری انتخاب‌شده معتبر نیست.")
                                return redirect("repairs:outsource_job", job_id=job.id)
                            try:
                                target_repair_id, target_issue_map = _create_target_repair(
                                    locked, locked.target_organization, customer_id or None
                                )
                            except ValidationError as exc:
                                messages.error(request, " ".join(exc.messages))
                                return redirect("repairs:outsource_job", job_id=job.id)
                        for issue_item in locked.issue_items.select_for_update().all():
                            target_id = target_issue_map.get(issue_item.pk)
                            if target_id and issue_item.target_issue_cost_id != target_id:
                                issue_item.target_issue_cost_id = target_id
                                issue_item.save(update_fields=["target_issue_cost_id", "updated_at"])
                        locked.status = "working"
                        locked.accepted_at = timezone.now()
                        locked.target_repair_id = target_repair_id
                        locked.target_updated_by = request.user
                        locked.save(update_fields=["status", "accepted_at", "target_repair_id", "target_updated_by", "updated_at"])
                        messages.success(request, "پذیرش واسپاری‌شده در پرونده‌های مقصد ثبت و وارد صف در حال تعمیر شد.")
                else:
                    if locked.status not in {"sent", "working"}:
                        messages.error(request, "نتیجه این واسپاری قبلاً ثبت شده و قابل بازنویسی نیست.")
                        return redirect("repairs:outsource_job", job_id=job.id)
                    issue_items = list(locked.issue_items.select_for_update().order_by("id"))
                    if issue_items:
                        updates = []
                        for item in issue_items:
                            raw_result = (request.POST.get(f"issue_{item.pk}_result") or "").strip()
                            if raw_result not in {"", "success", "failed", "no_action"}:
                                messages.error(request, f"نتیجه عیب «{item.title}» معتبر نیست.")
                                return redirect("repairs:outsource_job", job_id=job.id)
                            if not raw_result:
                                updates.append((item, "", Decimal("0"), ""))
                                continue
                            try:
                                amount = normalize_money(request.POST.get(f"issue_{item.pk}_cost_toman"))
                            except (TypeError, ValueError, ValidationError):
                                messages.error(request, f"هزینه عیب «{item.title}» معتبر نیست.")
                                return redirect("repairs:outsource_job", job_id=job.id)
                            note = _redact_shared_text((request.POST.get(f"issue_{item.pk}_note") or "").strip(), max_length=1200)
                            if raw_result == "success" and amount <= 0:
                                messages.error(request, f"برای عیب موفق «{item.title}» هزینه مقصد باید بیشتر از صفر باشد.")
                                return redirect("repairs:outsource_job", job_id=job.id)
                            if raw_result != "success" and amount != 0:
                                messages.error(request, f"برای عیب ناموفق/بدون اقدام «{item.title}» هزینه مقصد باید صفر باشد.")
                                return redirect("repairs:outsource_job", job_id=job.id)
                            if not note:
                                messages.error(request, f"گزارش فنی عیب «{item.title}» را وارد کنید.")
                                return redirect("repairs:outsource_job", job_id=job.id)
                            updates.append((item, raw_result, amount, note))
                        for item, raw_result, amount, note in updates:
                            item.target_result = raw_result
                            item.target_cost_toman = amount
                            item.target_note = note
                            item.target_updated_by = request.user
                            item.target_updated_at = timezone.now()
                            item.save(update_fields=["target_result", "target_cost_toman", "target_note", "target_updated_by", "target_updated_at", "updated_at"])

                        target_result, target_total = _outsource_result_summary(issue_items)
                        target_notes = [f"{item.title}: {item.target_result or 'در انتظار'} — {item.target_note}" for item in issue_items if item.target_result]
                        locked.target_result = target_result
                        locked.target_cost_toman = target_total
                        locked.target_note = _redact_shared_text("\n".join(target_notes), max_length=3000)
                        locked.status = "ready" if target_result else "working"
                        locked.accepted_at = locked.accepted_at or timezone.now()
                        locked.ready_at = timezone.now() if target_result else None
                        locked.target_updated_by = request.user
                        locked.save(update_fields=["target_result", "target_cost_toman", "target_note", "status", "accepted_at", "ready_at", "target_updated_by", "updated_at"])

                        target_schema = locked.target_schema_name or operational_schema_for_organization(locked.target_organization)
                        with tenant_schema_context(target_schema):
                            target_repair = Repair.all_objects.select_for_update().filter(
                                pk=locked.target_repair_id, organization_id=organization.pk
                            ).first()
                            if not target_repair:
                                raise ValidationError("پرونده مقصد برای ثبت نتیجه پیدا نشد؛ نتیجه واسپاری ذخیره نشد.")
                            for item in issue_items:
                                if not item.target_issue_cost_id:
                                    raise ValidationError(f"ردیف عیب «{item.title}» به پرونده مقصد متصل نیست.")
                                target_issue = RepairIssueCost.all_objects.select_for_update().filter(
                                    pk=item.target_issue_cost_id, repair=target_repair, organization_id=organization.pk
                                ).first()
                                if not target_issue:
                                    raise ValidationError(f"عیب «{item.title}» در پرونده مقصد پیدا نشد.")
                                target_issue.extra_cost = item.target_cost_toman if item.target_result == "success" else 0
                                target_issue.is_done = item.target_result == "success"
                                target_issue.note = item.target_note
                                target_issue.save(update_fields=["extra_cost", "is_done", "note", "updated_at"])
                            if target_result:
                                target_repair.status = "done"
                                target_repair.repair_result = "success" if all(x.target_result == "success" for x in issue_items) else "failed"
                            else:
                                target_repair.status = "repairing"
                                target_repair.repair_result = "pending"
                            target_repair.result_note = "نتیجه مستقل هر عیب در پرونده واسپاری ثبت شده است؛ برای وضعیت و هزینه هر ردیف به همین پرونده مراجعه کنید."
                            target_repair.save(update_fields=["status", "repair_result", "result_note"])

                        if target_result:
                            messages.success(request, f"نتیجهٔ {len(issue_items)} عیب به‌صورت مستقل ثبت و برای بررسی مبدأ ارسال شد.")
                        else:
                            pending_count = sum(1 for item in issue_items if not item.target_result)
                            messages.info(request, f"نتایج ذخیره شد؛ {pending_count} عیب هنوز در انتظار نتیجه است و واسپاری برای مبدأ نهایی نشده.")
                    else:
                        # Legacy single-result jobs remain operable without fabricating a per-issue split.
                        target_result = (request.POST.get("target_result") or "success").strip()
                        if target_result not in {"success", "failed", "no_action"}:
                            messages.error(request, "نتیجه تعمیر را از گزینه‌های معتبر انتخاب کنید.")
                            return redirect("repairs:outsource_job", job_id=job.id)
                        amount = normalize_money(request.POST.get("target_cost_toman"))
                        target_note = _redact_shared_text((request.POST.get("target_note") or "").strip(), max_length=3000)
                        if target_result == "success" and amount <= 0:
                            messages.error(request, "مبلغ واسپاری باید بیشتر از صفر باشد.")
                            return redirect("repairs:outsource_job", job_id=job.id)
                        if target_result != "success" and amount != 0:
                            messages.error(request, "برای تعمیر ناموفق یا بدون اقدام مبلغ خدمات باید صفر باشد.")
                            return redirect("repairs:outsource_job", job_id=job.id)
                        if not target_note:
                            messages.error(request, "گزارش فنی تعمیرگاه مقصد الزامی است.")
                            return redirect("repairs:outsource_job", job_id=job.id)
                        locked.target_result = target_result
                        locked.target_cost_toman = amount
                        locked.target_note = target_note
                        locked.status = "ready"
                        locked.accepted_at = locked.accepted_at or timezone.now()
                        locked.ready_at = timezone.now()
                        locked.target_updated_by = request.user
                        locked.save(update_fields=["target_result", "target_cost_toman", "target_note", "status", "accepted_at", "ready_at", "target_updated_by", "updated_at"])
                        messages.success(request, "نتیجه تعمیر و اطلاعات واسپاری برای تعمیرگاه مبدا ارسال شد.")
            return redirect("repairs:outsource_job", job_id=job.id)

        if is_source and action == "request_settlement":
            method = (request.POST.get("settlement_method") or "").strip()
            account_id = (request.POST.get("source_account_id") or "").strip()
            account_type = {"cash": "cash_box", "card": "card_reader", "transfer": "bank"}.get(method)
            if not account_type or not account_id.isdigit():
                messages.error(request, "روش پرداخت و حساب پرداخت تعمیرگاه مبدا را انتخاب کنید.")
                return redirect("repairs:outsource_job", job_id=job.id)
            try:
                validate_outsource_settlement_account(
                    method=method, account_id=account_id, organization_id=organization.pk
                )
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect("repairs:outsource_job", job_id=job.id)
            with public_schema_context(), transaction.atomic():
                locked = WorkshopOutsourceJob.objects.select_for_update().get(pk=job.id)
                if locked.source_organization_id != organization.pk:
                    raise Http404("این واسپاری از تعمیرگاه شما ارسال نشده است.")
                if locked.status != "finalized" or locked.target_result not in {"success", "partial"}:
                    messages.error(request, "فقط بدهی واسپاری تعمیر موفق و نهایی‌شده قابل پرداخت است.")
                    return redirect("repairs:outsource_job", job_id=job.id)
                if locked.settlement_status != "unpaid":
                    messages.info(request, "برای این واسپاری درخواست تسویه فعال یا تسویه نهایی ثبت شده است.")
                    return redirect("repairs:outsource_job", job_id=job.id)
                locked.settlement_status = "requested"
                locked.settlement_method = method
                locked.source_settlement_account_type = account_type
                locked.source_settlement_account_id = int(account_id)
                locked.settlement_requested_by = request.user
                locked.settlement_requested_at = timezone.now()
                locked.save(update_fields=[
                    "settlement_status", "settlement_method", "source_settlement_account_type",
                    "source_settlement_account_id", "settlement_requested_by", "settlement_requested_at",
                    "updated_at",
                ])
            messages.success(request, "درخواست پرداخت برای تعمیرگاه مقصد ارسال شد؛ پس از تأیید دریافت، سندهای هر دو دفتر مالی ثبت می‌شوند.")
            return redirect("repairs:outsource_job", job_id=job.id)

        if is_target and action == "confirm_settlement":
            account_id = (request.POST.get("target_account_id") or "").strip()
            if not account_id.isdigit():
                messages.error(request, "حساب دریافت تعمیرگاه مقصد را انتخاب کنید.")
                return redirect("repairs:outsource_job", job_id=job.id)
            try:
                with public_schema_context(), transaction.atomic():
                    fresh = WorkshopOutsourceJob.objects.select_for_update().select_related(
                        "source_organization", "target_organization"
                    ).get(pk=job.id)
                    if fresh.target_organization_id != organization.pk:
                        raise Http404("این تسویه برای تعمیرگاه شما نیست.")
                    posted = post_outsource_settlement(
                        job=fresh,
                        source_organization=fresh.source_organization,
                        target_organization=fresh.target_organization,
                        target_account_id=int(account_id),
                        confirmed_by=request.user,
                    )
                    fresh.settlement_status = "settled"
                    fresh.target_settlement_account_type = {
                        "cash": "cash_box", "card": "card_reader", "transfer": "bank"
                    }[fresh.settlement_method]
                    fresh.target_settlement_account_id = int(account_id)
                    fresh.source_settlement_transaction_id = posted["source_transaction_id"]
                    fresh.target_settlement_transaction_id = posted["target_transaction_id"]
                    fresh.settlement_confirmed_by = request.user
                    fresh.settlement_completed_at = timezone.now()
                    fresh.save(update_fields=[
                        "settlement_status", "target_settlement_account_type", "target_settlement_account_id",
                        "source_settlement_transaction_id", "target_settlement_transaction_id",
                        "settlement_confirmed_by", "settlement_completed_at", "updated_at",
                    ])
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect("repairs:outsource_job", job_id=job.id)
            messages.success(request, "دریافت تأیید شد و سند پرداخت مبدأ و دریافت مقصد در دفتر مالی هر دو تعمیرگاه ثبت شد.")
            return redirect("repairs:outsource_job", job_id=job.id)

        if is_target and action == "reject_settlement":
            with public_schema_context(), transaction.atomic():
                locked = WorkshopOutsourceJob.objects.select_for_update().get(pk=job.id)
                if locked.target_organization_id != organization.pk:
                    raise Http404("این تسویه برای تعمیرگاه شما نیست.")
                if locked.settlement_status != "requested":
                    messages.info(request, "درخواست تسویه‌ای برای ردکردن وجود ندارد.")
                else:
                    locked.settlement_status = "unpaid"
                    locked.settlement_method = ""
                    locked.source_settlement_account_type = ""
                    locked.source_settlement_account_id = None
                    locked.settlement_requested_by = None
                    locked.settlement_requested_at = None
                    locked.save(update_fields=[
                        "settlement_status", "settlement_method", "source_settlement_account_type",
                        "source_settlement_account_id", "settlement_requested_by", "settlement_requested_at",
                        "updated_at",
                    ])
            messages.info(request, "درخواست تسویه رد شد؛ هیچ سند مالی ثبت نشد و بدهی واسپاری باز ماند.")
            return redirect("repairs:outsource_job", job_id=job.id)

        if is_source and action == "cancel":
            with transaction.atomic():
                with public_schema_context():
                    locked = WorkshopOutsourceJob.objects.select_for_update().get(pk=job.id)
                    if locked.source_organization_id != organization.pk:
                        raise Http404("این واسپاری از تعمیرگاه شما ارسال نشده است.")
                    if locked.status not in {"sent", "working"}:
                        messages.error(request, "این واسپاری در این مرحله قابل لغو نیست.")
                        return redirect("repairs:outsource_job", job_id=job.id)
                    source_schema = locked.source_schema_name or operational_schema_for_organization(organization)
                    source_repair_id = locked.source_repair_id
                with tenant_schema_context(source_schema):
                    repair = Repair.all_objects.select_for_update().filter(
                        pk=source_repair_id, organization_id=organization.pk
                    ).first()
                    if repair and repair.status == "outsourced":
                        repair.status = "repairing"
                        repair.result_note = "واسپاری لغو شد؛ پرونده به تعمیرگاه مبدا برگشت."
                        repair.save(update_fields=["status", "result_note"])
                with public_schema_context():
                    locked.status = "cancelled"
                    locked.save(update_fields=["status", "updated_at"])
            messages.info(request, "واسپاری لغو و پرونده به صف تعمیر تعمیرگاه برگشت.")
            return redirect("repairs:outsource_hub")

        if is_source and action == "finalize":
            source_profit = normalize_money(request.POST.get("source_profit_toman"))
            source_note = (request.POST.get("source_note") or "").strip()[:2000]
            with transaction.atomic():
                with public_schema_context():
                    fresh = WorkshopOutsourceJob.objects.select_for_update().select_related(
                        "source_organization", "target_organization"
                    ).get(pk=job.id)
                    if fresh.source_organization_id != organization.pk:
                        raise Http404("این واسپاری از تعمیرگاه شما ارسال نشده است.")
                    if fresh.status == "finalized":
                        messages.info(request, "این واسپاری قبلاً نهایی و ثبت مالی شده است.")
                        return redirect("repairs:list")
                    if fresh.status != "ready" or fresh.target_result not in {"success", "partial", "failed", "no_action"}:
                        messages.error(request, "تعمیرگاه مقصد هنوز نتیجه و مبلغ نهایی واسپاری را ثبت نکرده است.")
                        return redirect("repairs:outsource_job", job_id=job.id)
                    if fresh.target_result in {"success", "partial"} and fresh.target_cost_toman <= 0:
                        messages.error(request, "برای تعمیر موفق، مبلغ نهایی مقصد باید بیشتر از صفر باشد.")
                        return redirect("repairs:outsource_job", job_id=job.id)
                    if fresh.target_result in {"failed", "no_action"} and fresh.target_cost_toman != 0:
                        messages.error(request, "برای نتیجه ناموفق یا بدون اقدام، مبلغ خدمات مقصد باید صفر باشد.")
                        return redirect("repairs:outsource_job", job_id=job.id)
                    source_org = fresh.source_organization
                    target_org = fresh.target_organization
                    target_workshop_name = target_org.name
                    source_schema = fresh.source_schema_name or operational_schema_for_organization(source_org)

                with tenant_schema_context(source_schema):
                    repair = get_object_or_404(
                        Repair.all_objects.select_for_update(),
                        pk=fresh.source_repair_id,
                        organization_id=source_org.pk,
                    )
                    issue = None
                    per_issue_items = []
                    if fresh.issue_items.exists():
                        per_issue_items = list(fresh.issue_items.select_for_update().order_by("id"))
                    if per_issue_items:
                        if any(not item.target_result for item in per_issue_items):
                            messages.error(request, "نتیجه همه عیب‌های واسپاری‌شده باید در مقصد ثبت شود.")
                            return redirect("repairs:outsource_job", job_id=job.id)
                        delegated_ids = [item.source_issue_cost_id for item in per_issue_items]
                        source_issues = {
                            row.pk: row for row in RepairIssueCost.all_objects.select_for_update().filter(
                                pk__in=delegated_ids, repair=repair, organization_id=source_org.pk
                            )
                        }
                        source_labor_total = Decimal("0")
                        success_rows = []
                        source_updates = []
                        for item in per_issue_items:
                            source_issue = source_issues.get(item.source_issue_cost_id)
                            if not source_issue:
                                raise ValidationError(f"عیب مبدأ «{item.title}» برای نهایی‌سازی پیدا نشد.")
                            try:
                                labor = normalize_money(request.POST.get(f"source_labor_{item.pk}"))
                            except (TypeError, ValueError, ValidationError):
                                messages.error(request, f"اجرت تعمیرگاه مبدأ برای عیب «{item.title}» معتبر نیست.")
                                return redirect("repairs:outsource_job", job_id=job.id)
                            if labor < 0:
                                messages.error(request, f"اجرت عیب «{item.title}» نمی‌تواند منفی باشد.")
                                return redirect("repairs:outsource_job", job_id=job.id)
                            note_parts = [f"OUTSOURCE_JOB:{fresh.public_id}", f"نتیجه عیب مقصد: {item.target_result}", f"گزارش مقصد: {item.target_note}"]
                            if source_note:
                                note_parts.append(f"یادداشت مبدأ: {source_note}")
                            source_updates.append((item, source_issue, labor, "\n".join(note_parts)))
                        for item, source_issue, labor, issue_note in source_updates:
                            item.source_labor_toman = labor if item.target_result == "success" else Decimal("0")
                            item.source_note = _redact_shared_text(source_note, max_length=1200)
                            item.source_confirmed_by = request.user
                            item.source_confirmed_at = timezone.now()
                            item.save(update_fields=["source_labor_toman", "source_note", "source_confirmed_by", "source_confirmed_at", "updated_at"])
                            if item.target_result == "success":
                                source_issue.extra_cost = item.target_cost_toman
                                source_issue.shop_profit = labor
                                source_issue.is_done = True
                                success_rows.append((item, source_issue))
                                source_labor_total += labor
                            else:
                                # No destination charge is posted for a failed issue;
                                # the source keeps it open for its own repair attempt.
                                source_issue.is_done = False
                            source_issue.note = issue_note
                            source_issue.save(update_fields=["extra_cost", "shop_profit", "is_done", "note", "updated_at"])
                        source_profit = source_labor_total
                        issue = success_rows[0][1] if success_rows else None
                        sync_repair_invoice_total(repair)
                        unresolved = repair.issue_costs.filter(is_done=False).exists()
                        repair.status = "done" if not unresolved else "repairing"
                        repair.repair_result = "success" if not unresolved else "pending"
                        repair.result_note = (
                            f"واگذاری چندعیبی بررسی شد: {sum(1 for item in per_issue_items if item.target_result == 'success')} موفق، "
                            f"{sum(1 for item in per_issue_items if item.target_result == 'failed')} ناموفق، "
                            f"{sum(1 for item in per_issue_items if item.target_result == 'no_action')} بدون اقدام. "
                            "هزینه مقصد و اجرت مبدأ برای هر عیب جداگانه ثبت شده است."
                        )
                    elif fresh.target_result in {"success", "partial"}:
                        marker = f"OUTSOURCE_JOB:{fresh.public_id}"
                        delegated_issue_ids = fresh.source_issue_cost_ids or (
                            [fresh.source_issue_cost_id] if fresh.source_issue_cost_id else []
                        )
                        delegated_issues = list(RepairIssueCost.all_objects.select_for_update().filter(
                            pk__in=delegated_issue_ids, repair=repair, organization_id=source_org.pk
                        ).order_by("id"))
                        if delegated_issues:
                            issue = delegated_issues[0]
                        elif fresh.source_issue_cost_id:
                            issue = RepairIssueCost.all_objects.filter(
                                pk=fresh.source_issue_cost_id, repair=repair, organization_id=source_org.pk
                            ).first()
                        if not issue:
                            issue = RepairIssueCost.all_objects.filter(
                                repair=repair, organization_id=source_org.pk, note__contains=marker
                            ).first()
                        aggregate_title = _outsource_issue_title(fresh)
                        note_parts = [marker, f"واگذاری عیب‌های «{aggregate_title}» به {target_workshop_name}"]
                        if delegated_issue_ids:
                            note_parts.append("شناسه عیب‌های واگذار‌شده: " + ",".join(str(value) for value in delegated_issue_ids))
                        if fresh.target_note:
                            note_parts.append(f"گزارش مقصد: {fresh.target_note}")
                        if fresh.source_note:
                            note_parts.append(f"دستور اولیه مبدا: {fresh.source_note}")
                        if source_note:
                            note_parts.append(f"یادداشت نهایی مبدا: {source_note}")
                        if issue:
                            issue.title = f"واگذاری: {aggregate_title}"[:200]
                            issue.extra_cost = fresh.target_cost_toman
                            issue.shop_profit = source_profit
                            issue.note = "\n".join(note_parts)
                            issue.is_done = True
                            issue.save(update_fields=["title", "extra_cost", "shop_profit", "note", "is_done", "updated_at"])
                        else:
                            issue = RepairIssueCost.all_objects.create(
                                organization_id=source_org.pk,
                                repair=repair,
                                title=_outsource_issue_title(fresh),
                                extra_cost=fresh.target_cost_toman,
                                shop_profit=source_profit,
                                note="\n".join(note_parts),
                                is_done=True,
                                assigned_by=request.user,
                            )
                        for included_issue in delegated_issues:
                            if included_issue.pk == issue.pk:
                                continue
                            previous_cost = included_issue.extra_cost
                            included_issue.extra_cost = 0
                            included_issue.shop_profit = 0
                            included_issue.is_done = True
                            included_issue.note = "\n".join([
                                marker,
                                f"این عیب در ردیف تجمیعی واسپاری «{aggregate_title}» محاسبه شده است.",
                                f"برآورد پیش از واسپاری: {previous_cost}",
                            ])
                            included_issue.save(update_fields=["extra_cost", "shop_profit", "is_done", "note", "updated_at"])
                        sync_repair_invoice_total(repair)
                        unresolved = repair.issue_costs.filter(is_done=False).exists()
                        repair.status, repair.repair_result = _outsource_final_repair_state("success", unresolved)
                        repair.result_note = (
                            f"عیب «{_outsource_issue_title(fresh)}» با واسپاری تکمیل شد؛ هزینه همکار "
                            f"{int(fresh.target_cost_toman):,} تومان + سود تعمیرگاه "
                            f"{int(source_profit):,} تومان. "
                            + ("سایر عیب‌ها در تعمیرگاه مبدأ باز هستند." if unresolved else "همه عیب‌های ثبت‌شده تکمیل شدند.")
                        )
                    else:
                        # Do not zero the whole invoice or refund previous deposits:
                        # the failed outcome applies only to this delegated issue.
                        repair.status, repair.repair_result = _outsource_final_repair_state(
                            fresh.target_result, repair.issue_costs.filter(is_done=False).exists()
                        )
                        repair.result_note = (
                            f"نتیجه عیب «{_outsource_issue_title(fresh)}» در مقصد: "
                            f"{'تعمیر ناموفق' if fresh.target_result == 'failed' else 'بدون اقدام'}. "
                            f"هزینه این عیب صفر است؛ هزینه عیب‌های تکمیل‌شده حفظ شده و پرونده برای ادامه تعمیر باز می‌ماند. "
                            f"{fresh.target_note}"
                        )
                    repair.save(update_fields=["status", "repair_result", "result_note"])

                finance = None
                if fresh.target_result in {"success", "partial"} and fresh.target_cost_toman > 0:
                    finance = post_outsource_financial_entries(
                        job=fresh,
                        source_organization=source_org,
                        target_organization=target_org,
                        source_issue_cost_id=issue.id,
                    )
                with public_schema_context():
                    fresh.status = "finalized"
                    fresh.source_profit_toman = source_profit if fresh.target_result in {"success", "partial"} else 0
                    # The final source note is explicitly an internal workshop
                    # note. It is already persisted in the source tenant's
                    # RepairIssueCost above and must not be copied back into the
                    # shared/public outsource row visible to the target tenant.
                    if finance:
                        fresh.source_issue_cost_id = issue.id
                        fresh.source_schema_name = finance["source_schema_name"]
                        fresh.target_schema_name = finance["target_schema_name"]
                        fresh.source_financial_transaction_id = finance["source_financial_transaction_id"]
                        fresh.target_financial_transaction_id = finance["target_financial_transaction_id"]
                        fresh.accounting_posted_at = timezone.now()
                    fresh.source_finalized_by = request.user
                    fresh.finalized_at = timezone.now()
                    fresh.save(update_fields=[
                        "status", "source_profit_toman", "source_issue_cost_id",
                        "source_schema_name", "target_schema_name", "source_financial_transaction_id",
                        "target_financial_transaction_id", "accounting_posted_at", "source_finalized_by",
                        "finalized_at", "updated_at",
                    ])
                transaction.on_commit(lambda: safe_sync_repair_observations(repair))
            if fresh.target_result in {"success", "partial"}:
                if repair.status == "done":
                    messages.success(request, "همه عیب‌های پذیرش تکمیل شد؛ فاکتور مشتری و بدهی/مطالبه بین دو تعمیرگاه ثبت شدند.")
                else:
                    messages.success(request, "این عیب با موفقیت تکمیل شد؛ سایر عیب‌ها در پرونده تعمیرگاه مبدأ باز ماندند.")
            else:
                messages.warning(request, "این عیب در مقصد تکمیل نشد؛ فاکتور عیب‌های دیگر و دریافتی‌های قبلی تغییر نکرد و پرونده برای ادامه تعمیر باز ماند.")
            return redirect("repairs:list")

    with public_schema_context():
        job = WorkshopOutsourceJob.objects.select_related("source_organization", "target_organization").get(pk=job.id)
    settlement_accounts = {}
    if can_manage:
        settlement_accounts = {
            "cash_boxes": list(CashBox.all_objects.filter(organization_id=organization.pk, is_active=True).order_by("-is_default", "title")),
            "card_readers": list(CardReader.all_objects.filter(organization_id=organization.pk, is_active=True).select_related("bank").order_by("-is_default", "name")),
            "bank_accounts": list(BankAccount.all_objects.filter(organization_id=organization.pk, is_active=True).order_by("name")),
        }
    target_repair = None
    if is_target and job.target_repair_id:
        target_schema = job.target_schema_name or operational_schema_for_organization(organization)
        if target_schema:
            with tenant_schema_context(target_schema):
                target_repair = Repair.all_objects.filter(
                    pk=job.target_repair_id, organization_id=organization.pk
                ).select_related("device", "device__customer").first()
    outsource_customer_candidates = []
    mapped_outsource_customer_id = None
    if is_target and job.status == "sent":
        target_schema = job.target_schema_name or operational_schema_for_organization(organization)
        if target_schema:
            source_name = (job.source_organization.name or "").strip()
            source_phone = _sms_mobile(job.source_organization.phone)
            with tenant_schema_context(target_schema):
                mapped = Customer.all_objects.filter(
                    organization_id=organization.pk,
                    external_organization_id=job.source_organization_id,
                ).first()
                mapped_outsource_customer_id = mapped.pk if mapped else None
                match = Q(name__iexact=source_name) | Q(shop_name__iexact=source_name)
                if source_phone:
                    match |= Q(phone=source_phone)
                outsource_customer_candidates = list(
                    Customer.all_objects.filter(organization_id=organization.pk)
                    .filter(match).order_by("name", "pk")[:100]
                )
                if mapped and mapped.pk not in {row.pk for row in outsource_customer_candidates}:
                    outsource_customer_candidates.insert(0, mapped)
    return render(request, "repairs/outsource_job.html", {
        "job": job,
        "outsource_issues": list(job.issue_items.all()),
        "is_source": is_source,
        "is_target": is_target,
        "can_manage_outsource": can_manage,
        "settlement_accounts": settlement_accounts,
        "target_repair": target_repair,
        "outsource_customer_candidates": outsource_customer_candidates,
        "mapped_outsource_customer_id": mapped_outsource_customer_id,
    })
