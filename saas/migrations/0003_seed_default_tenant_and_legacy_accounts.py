from datetime import timedelta

from django.db import migrations
from django.utils import timezone


def forwards(apps, schema_editor):
    User = apps.get_model("auth", "User")
    Group = apps.get_model("auth", "Group")
    Organization = apps.get_model("saas", "Organization")
    AccountProfile = apps.get_model("saas", "AccountProfile")
    Membership = apps.get_model("saas", "OrganizationMembership")
    Plan = apps.get_model("saas", "SubscriptionPlan")
    Subscription = apps.get_model("saas", "Subscription")
    WorkshopProfile = apps.get_model("repairs", "WorkshopProfile")

    # With django-tenants this shared migration runs in the public schema,
    # while the repairs/billing/etc. tables are created only in tenant
    # schemas. Migration state still exposes those models, so querying them
    # unconditionally fails on a clean database with UndefinedTable.
    #
    # Keep the legacy data migration working for non-schema installations,
    # but only touch tenant models whose tables actually exist in the schema
    # currently being migrated.
    existing_tables = set(schema_editor.connection.introspection.table_names())

    legacy_workshop = None
    if WorkshopProfile._meta.db_table in existing_tables:
        legacy_workshop = WorkshopProfile.objects.order_by("pk").first()
    owner = User.objects.filter(is_superuser=True).order_by("pk").first() or User.objects.filter(is_staff=True).order_by("pk").first()
    org_name = getattr(legacy_workshop, "name", "",) or "ایران فیکس"
    organization, _ = Organization.objects.get_or_create(
        slug="iranfixit-default",
        defaults={
            "name": org_name,
            "organization_type": "workshop",
            "owner": owner,
            "status": "active",
            "phone": getattr(legacy_workshop, "mobile", "") or "",
            "email": getattr(legacy_workshop, "email", "") or "",
            "province": getattr(legacy_workshop, "province", "") or "",
            "city": getattr(legacy_workshop, "city", "") or "",
            "address": getattr(legacy_workshop, "address", "") or "",
            "is_default": True,
        },
    )
    if not organization.is_default or organization.status != "active":
        organization.is_default = True
        organization.status = "active"
        organization.save(update_fields=["is_default", "status", "updated_at"])

    tenant_models = [
        ("customers", "Customer"),
        ("devices", "Device"),
        ("technicians", "Technician"),
        ("repairs", "Repair"),
        ("repairs", "RepairAttachment"),
        ("repairs", "RepairIssueCost"),
        ("repairs", "PartRequest"),
        ("repairs", "PartOffer"),
        ("repairs", "InventoryCategory"),
        ("repairs", "InventoryPart"),
        ("repairs", "InventoryMovement"),
        ("repairs", "RepairFinancialSetting"),
        ("repairs", "RepairNotification"),
        ("repairs", "WarrantyPlan"),
        ("repairs", "RepairWarranty"),
        ("repairs", "WarrantyClaim"),
        ("repairs", "SmsProviderSetting"),
        ("repairs", "SmsTemplate"),
        ("repairs", "CustomerRepairRequest"),
        ("repairs", "WorkshopProfile"),
        ("repairs", "PersonProfile"),
        ("repairs", "OnlineRepairLead"),
        ("repairs", "AuctionItem"),
        ("repairs", "AuctionBid"),
        ("billing", "Invoice"),
        ("billing", "BankAccount"),
        ("billing", "AccountParty"),
        ("billing", "ExpenseCategory"),
        ("billing", "PettyCashFund"),
        ("billing", "FinancialTransaction"),
        ("billing", "CheckBook"),
        ("billing", "Check"),
        ("billing", "PaymentGatewaySetting"),
        ("billing", "PaymentTransaction"),
    ]
    for app_label, model_name in tenant_models:
        model = apps.get_model(app_label, model_name)
        if model._meta.db_table in existing_tables:
            model.objects.filter(organization__isnull=True).update(organization=organization)

    starter, _ = Plan.objects.get_or_create(
        code="starter",
        defaults={
            "name": "شروع",
            "period": "monthly",
            "price_toman": 0,
            "trial_days": 14,
            "max_internal_users": 5,
            "max_technicians": 5,
            "max_repairs_per_month": 500,
            "storage_mb": 2048,
            "sms_quota": 0,
            "allow_parts_market": True,
            "allow_auction": True,
            "allow_accounting": True,
            "is_active": True,
            "sort_order": 10,
        },
    )
    Plan.objects.get_or_create(
        code="growth",
        defaults={
            "name": "رشد",
            "period": "monthly",
            "price_toman": 1490000,
            "trial_days": 14,
            "max_internal_users": 10,
            "max_technicians": 8,
            "max_repairs_per_month": 1000,
            "storage_mb": 10240,
            "sms_quota": 1000,
            "allow_parts_market": True,
            "allow_auction": True,
            "allow_accounting": True,
            "allow_api": True,
            "is_active": True,
            "sort_order": 20,
        },
    )
    Plan.objects.get_or_create(
        code="enterprise",
        defaults={
            "name": "سازمانی",
            "period": "monthly",
            "price_toman": 3990000,
            "trial_days": 14,
            "max_internal_users": 50,
            "max_technicians": 50,
            "max_repairs_per_month": 10000,
            "storage_mb": 51200,
            "sms_quota": 5000,
            "allow_parts_market": True,
            "allow_auction": True,
            "allow_accounting": True,
            "allow_api": True,
            "allow_custom_domain": True,
            "is_active": True,
            "sort_order": 30,
        },
    )
    Subscription.objects.get_or_create(
        organization=organization,
        status="active",
        defaults={
            "plan": starter,
            "starts_at": timezone.now(),
            "ends_at": timezone.now() + timedelta(days=3650),
            "amount_toman": 0,
            "note": "اشتراک سازگار با پروژه پیش از SaaS؛ داده‌های قبلی به تعمیرگاه پیش‌فرض منتقل شدند.",
        },
    )

    owner_assigned = False
    for user in User.objects.all().order_by("pk"):
        names = set(user.groups.values_list("name", flat=True))
        if user.is_superuser:
            public_role = "platform_admin"
            status = "active"
            membership_role = None
            internal = False
        elif names.intersection({"پنل: فروشنده قطعه", "فروشنده قطعه", "seller", "supplier", "vendor"}):
            public_role = "supplier"
            status = "active"
            membership_role = None
            internal = False
        elif names.intersection({"پنل: تکنسین", "تکنسین", "تعمیرکار", "technician"}):
            public_role = "technician"
            status = "active"
            membership_role = "technician"
            internal = False
        elif names.intersection({"پنل: پیک", "پیک", "courier"}):
            public_role = "courier"
            status = "active"
            membership_role = "courier"
            internal = False
        elif names.intersection({"پنل: مدیر کل", "مدیر کل", "admin", "administrator", "owner"}) or (user.is_staff and not owner_assigned):
            public_role = "workshop_owner"
            status = "active"
            membership_role = "owner" if not owner_assigned else "admin"
            internal = False
            owner_assigned = True
            if organization.owner_id is None:
                organization.owner_id = user.pk
                organization.save(update_fields=["owner", "updated_at"])
        elif names.intersection({"پنل: مدیر", "مدیر", "manager"}) or user.is_staff:
            public_role = "workshop_staff"
            status = "active"
            membership_role = "manager"
            internal = True
        elif names.intersection({"پنل: مالی", "مالی", "حسابدار", "finance", "accountant"}):
            public_role = "workshop_staff"
            status = "active"
            membership_role = "accountant"
            internal = True
        elif names.intersection({"پنل: پذیرش", "پذیرش", "اپراتور", "reception", "operator"}):
            public_role = "workshop_staff"
            status = "active"
            membership_role = "reception"
            internal = True
        else:
            public_role = "individual"
            status = "active"
            membership_role = None
            internal = False

        AccountProfile.objects.get_or_create(
            user=user,
            defaults={
                "public_role": public_role,
                "status": status,
                "phone": user.username,
                "organization_name": organization.name if membership_role else "",
                "approved_at": timezone.now(),
                "metadata": {"migrated_from_version": "17"},
            },
        )
        if membership_role:
            Membership.objects.get_or_create(
                organization=organization,
                user=user,
                defaults={
                    "role": membership_role,
                    "status": "active",
                    "is_primary": True,
                    "is_internal_account": internal,
                },
            )


def backwards(apps, schema_editor):
    # Data migration is intentionally irreversible; deleting tenant links would mix records again.
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0002_alter_organizationmembership_role"),
        ("customers", "0006_customer_organization_alter_customer_phone_and_more"),
        ("devices", "0007_device_organization"),
        ("technicians", "0004_technician_organization"),
        ("repairs", "0034_auctionbid_bidder_user_auctionbid_organization_and_more"),
        ("billing", "0014_accountparty_organization_bankaccount_organization_and_more"),
    ]
    operations = [migrations.RunPython(forwards, backwards)]
