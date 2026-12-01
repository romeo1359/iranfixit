from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.db.models import Q
from django.http import HttpResponseForbidden
from django.shortcuts import redirect

from .models import OrganizationMembership


def platform_admin_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), "/saas-admin/login/")
        if not request.user.is_superuser:
            return HttpResponseForbidden("این بخش فقط برای مدیر پلتفرم قابل دسترسی است.")
        return view_func(request, *args, **kwargs)
    return wrapper


def active_account_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), "/login/")
        profile = getattr(request.user, "saas_profile", None)
        if not profile or profile.status != "active":
            return redirect("saas:account_status")
        return view_func(request, *args, **kwargs)
    return wrapper


def workshop_admin_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), "/login/")
        organization = getattr(request, "organization", None)
        profile = getattr(request.user, "saas_profile", None)
        # Suppliers have their own commercial catalogue. Resolve the supplier
        # organization explicitly so default workshop tenants or unrelated
        # memberships do not block the catalogue with a workshop-only message.
        path_info = getattr(request, "path_info", "")
        is_supplier_catalog = path_info.startswith("/supplier/catalog/")
        has_supplier_identity = bool(profile and profile.public_role == "supplier")
        if is_supplier_catalog and not has_supplier_identity:
            try:
                from repairs.models import PartSeller
                has_supplier_identity = PartSeller.objects.filter(user=request.user, is_active=True).exists()
            except Exception:
                has_supplier_identity = False
        if is_supplier_catalog and has_supplier_identity:
            from .models import Organization
            organization = Organization.objects.filter(
                Q(owner=request.user) | Q(memberships__user=request.user, memberships__status="active"),
                organization_type=Organization.TYPE_SUPPLIER,
                status__in=["pending", "trial", "active"],
            ).distinct().order_by("-updated_at", "-id").first()
            request.organization = organization
            # The supplier catalogue is part of the supplier business account, not
            # the workshop internal-user area. Some legacy supplier accounts only
            # have a PartSeller record and no OrganizationMembership, so let the
            # view resolve/create the supplier organization instead of blocking here.
            if profile is None or profile.status == "active" or getattr(profile, "public_role", "") == "supplier":
                request.organization_membership = None
                return view_func(request, *args, **kwargs)
        elif not organization and profile and profile.public_role == "supplier":
            from .models import Organization
            organization = Organization.objects.filter(
                Q(owner=request.user) | Q(memberships__user=request.user, memberships__status="active"),
                organization_type=Organization.TYPE_SUPPLIER,
                status__in=["pending", "trial", "active"],
            ).distinct().order_by("-updated_at", "-id").first()
            request.organization = organization
        elif not is_supplier_catalog:
            from .models import Organization
            owns_or_belongs = Organization.objects.filter(
                Q(owner=request.user) | Q(memberships__user=request.user, memberships__status="active"),
                status__in=["pending", "trial", "active"],
            ).distinct()
            if not organization or not owns_or_belongs.filter(pk=getattr(organization, "pk", None)).exists():
                preferred = owns_or_belongs.filter(organization_type=Organization.TYPE_WORKSHOP).order_by("-updated_at", "-id").first()
                organization = preferred or owns_or_belongs.order_by("-updated_at", "-id").first()
                request.organization = organization
        membership = OrganizationMembership.objects.filter(
            organization=organization,
            user=request.user,
            status="active",
            role__in=["owner", "admin", "manager"],
        ).first()
        # Business owners such as approved suppliers may not have an internal
        # workshop membership, but they still own their SaaS organization and
        # must be able to buy suitable modules from the catalogue.
        if not membership and organization and organization.owner_id == request.user.id:
            request.organization_membership = None
            return view_func(request, *args, **kwargs)
        if not membership:
            return HttpResponseForbidden("فقط مالک یا مدیر کسب‌وکار می‌تواند این بخش را مدیریت کند.")
        request.organization_membership = membership
        return view_func(request, *args, **kwargs)
    return wrapper


def catalog_access_required(view_func):
    """Allow active business members to see/buy from the SaaS sales catalog.

    This is intentionally broader than workshop_admin_required. The catalog is
    a sales and billing surface, not an internal staff-management screen.
    """
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), "/login/")
        organization = getattr(request, "organization", None)
        profile = getattr(request.user, "saas_profile", None)
        path_info = getattr(request, "path_info", "")
        is_supplier_catalog = path_info.startswith("/supplier/catalog/")
        has_supplier_identity = bool(profile and profile.public_role == "supplier")
        if is_supplier_catalog and not has_supplier_identity:
            try:
                from repairs.models import PartSeller
                has_supplier_identity = PartSeller.objects.filter(user=request.user, is_active=True).exists()
            except Exception:
                has_supplier_identity = False
        if is_supplier_catalog and has_supplier_identity:
            from .models import Organization
            organization = Organization.objects.filter(
                Q(owner=request.user) | Q(memberships__user=request.user, memberships__status="active"),
                organization_type=Organization.TYPE_SUPPLIER,
                status__in=["pending", "trial", "active"],
            ).distinct().order_by("-updated_at", "-id").first()
            request.organization = organization
            if profile is None or profile.status == "active" or getattr(profile, "public_role", "") == "supplier":
                request.organization_membership = None
                return view_func(request, *args, **kwargs)
        elif not organization and profile and profile.public_role == "supplier":
            from .models import Organization
            organization = Organization.objects.filter(
                Q(owner=request.user) | Q(memberships__user=request.user, memberships__status="active"),
                organization_type=Organization.TYPE_SUPPLIER,
                status__in=["pending", "trial", "active"],
            ).distinct().order_by("-updated_at", "-id").first()
            request.organization = organization
        elif not is_supplier_catalog:
            from .models import Organization
            owns_or_belongs = Organization.objects.filter(
                Q(owner=request.user) | Q(memberships__user=request.user, memberships__status="active"),
                status__in=["pending", "trial", "active"],
            ).distinct()
            if not organization or not owns_or_belongs.filter(pk=getattr(organization, "pk", None)).exists():
                preferred = owns_or_belongs.filter(
                    organization_type=Organization.TYPE_WORKSHOP
                ).order_by("-updated_at", "-id").first()
                organization = preferred or owns_or_belongs.order_by("-updated_at", "-id").first()
                request.organization = organization

        membership = OrganizationMembership.objects.filter(
            organization=organization,
            user=request.user,
            status="active",
        ).first()
        if membership or (organization and organization.owner_id == request.user.id):
            request.organization_membership = membership
            return view_func(request, *args, **kwargs)
        return HttpResponseForbidden("برای مشاهده و خرید از کاتالوگ امکانات باید عضو فعال همین کسب‌وکار باشید.")
    return wrapper


def financial_access_required(view_func):
    """Require authenticated, tenant-scoped finance authorization.

    Tenant routing alone is not an authorization boundary.  Every finance
    surface must verify the active business membership as well.  Platform
    superadmins can see finance only while explicit support mode points at the
    same organization.
    """
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), "/login/")
        organization = getattr(request, "organization", None)
        if not organization:
            return HttpResponseForbidden("فضای کاری مالی فعال پیدا نشد.")

        if request.user.is_superuser:
            support_org_id = request.session.get("support_organization_id")
            if str(support_org_id or "") != str(organization.pk):
                return HttpResponseForbidden("مدیر پلتفرم فقط از نمای پشتیبانی همان تعمیرگاه به اطلاعات مالی دسترسی دارد.")
            request.organization_membership = None
        else:
            membership = OrganizationMembership.objects.filter(
                organization=organization,
                user=request.user,
                status="active",
                role__in=["owner", "admin", "manager", "accountant"],
            ).first()
            is_owner = organization.owner_id == request.user.id
            if not membership and not is_owner:
                return HttpResponseForbidden("دسترسی حسابداری فقط برای مالک، مدیر یا حسابدار فعال همین تعمیرگاه مجاز است.")
            request.organization_membership = membership

        from .services import active_module_codes_for
        if "accounting" not in set(active_module_codes_for(organization)):
            return HttpResponseForbidden("ماژول حسابداری برای این تعمیرگاه فعال نیست.")
        return view_func(request, *args, **kwargs)
    return wrapper
