from calendar import monthrange
from datetime import timedelta

from django.db import migrations
from django.utils import timezone


def add_months(value, months):
    month_index = value.month - 1 + int(months)
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def normalize_terms(apps, schema_editor):
    Plan = apps.get_model("saas", "SubscriptionPlan")
    Subscription = apps.get_model("saas", "Subscription")
    ModuleSubscription = apps.get_model("saas", "OrganizationModuleSubscription")
    PurchaseInvoice = apps.get_model("saas", "SaasPurchaseInvoice")

    free = Plan.objects.filter(code="free").first()
    annual = Plan.objects.filter(code="annual-panel").first()
    if free:
        free.duration_months = 18
        free.save(update_fields=["duration_months"])
        for row in Subscription.objects.filter(plan=free, status__in=["trial", "active"]):
            expected = add_months(row.starts_at, 18)
            if row.ends_at > expected + timedelta(days=35) or row.ends_at < row.starts_at:
                row.ends_at = expected
                row.save(update_fields=["ends_at", "updated_at"])
    if annual:
        annual.duration_months = 12
        annual.save(update_fields=["duration_months"])
        for row in Subscription.objects.filter(plan=annual, status__in=["trial", "active"]):
            expected = add_months(row.starts_at, 12)
            if row.ends_at > expected + timedelta(days=35) or row.ends_at < row.starts_at:
                row.ends_at = expected
                row.save(update_fields=["ends_at", "updated_at"])

    for row in ModuleSubscription.objects.filter(status="active", ends_at__isnull=True):
        row.ends_at = add_months(row.starts_at, 12)
        row.save(update_fields=["ends_at", "updated_at"])

    # Repair entitlements for invoices that were approved before the activation bug was fixed.
    now = timezone.now()
    invoices = PurchaseInvoice.objects.filter(status__in=["paid", "manual_approved"], paid_at__isnull=False)
    for invoice in invoices.iterator():
        marker = f"فاکتور SaaS #{invoice.pk}"
        if invoice.kind == "annual_panel" and invoice.plan_id:
            target_plan = Plan.objects.filter(pk=invoice.plan_id).first()
            if not target_plan:
                continue
            existing = Subscription.objects.filter(organization_id=invoice.organization_id, note__contains=marker).first()
            if not existing:
                Subscription.objects.filter(
                    organization_id=invoice.organization_id,
                    status__in=["trial", "active", "past_due"],
                ).update(status="expired", ends_at=invoice.paid_at or now)
                Subscription.objects.create(
                    organization_id=invoice.organization_id,
                    plan_id=invoice.plan_id,
                    status="active",
                    starts_at=invoice.paid_at or now,
                    ends_at=add_months(invoice.paid_at or now, target_plan.duration_months or 12),
                    amount_toman=invoice.amount_toman,
                    note=f"فعال‌سازی خودکار با پرداخت {marker}",
                )
        elif invoice.kind == "module" and invoice.module_id:
            row, created = ModuleSubscription.objects.get_or_create(
                organization_id=invoice.organization_id,
                module_id=invoice.module_id,
                defaults={
                    "status": "active",
                    "starts_at": invoice.paid_at or now,
                    "ends_at": add_months(invoice.paid_at or now, 12),
                    "amount_toman": invoice.amount_toman,
                    "purchased_by_id": invoice.purchased_by_id,
                    "note": f"اشتراک سالانه ماژول با {marker}",
                },
            )
            if not created and not row.ends_at:
                row.ends_at = add_months(row.starts_at, 12)
                row.save(update_fields=["ends_at", "updated_at"])


class Migration(migrations.Migration):
    dependencies = [("saas", "0024_plan_duration_discount")]
    operations = [migrations.RunPython(normalize_terms, migrations.RunPython.noop)]
