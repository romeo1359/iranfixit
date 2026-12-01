from __future__ import annotations

import base64
import hashlib
import re
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.core.exceptions import ValidationError
from django.db import connection, models, transaction
from django.utils import timezone
from cryptography.fernet import Fernet, InvalidToken

try:
    if not getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        raise ImportError("django-tenants disabled for this settings module")
    from django_tenants.models import DomainMixin, TenantMixin
except Exception:  # pragma: no cover - keeps local tooling usable before pip install or in SQLite mode.
    try:
        from django_tenants.postgresql_backend.base import _check_schema_name
    except Exception:  # pragma: no cover - only used before dependencies are installed.
        _check_schema_name = lambda value: None

    class TenantMixin(models.Model):
        schema_name = models.CharField(
            max_length=63,
            unique=True,
            db_index=True,
            validators=[_check_schema_name],
        )
        auto_create_schema = False
        auto_drop_schema = False

        class Meta:
            abstract = True

    class DomainMixin(models.Model):
        domain = models.CharField(max_length=253, unique=True, db_index=True)
        tenant = models.ForeignKey("saas.Organization", on_delete=models.CASCADE, related_name="domains")
        is_primary = models.BooleanField(default=True, db_index=True)

        class Meta:
            abstract = True

from .managers import TenantManager

NATIONAL_CODE_VALIDATOR = RegexValidator(r"^\d{10}$", "کد ملی باید دقیقاً ۱۰ رقم باشد.")

SCHEMA_RE = re.compile(r"[^a-z0-9_]+")


def _platform_private_cipher():
    material = (getattr(settings, "SECRET_KEY", "") or "iranfixit").encode("utf-8")
    key = base64.urlsafe_b64encode(hashlib.sha256(material).digest())
    return Fernet(key)


def encrypt_platform_private(value: str) -> str:
    value = str(value or "").strip()
    if not value:
        return ""
    return "enc:v1:" + _platform_private_cipher().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_platform_private(value: str) -> str:
    value = str(value or "")
    if not value.startswith("enc:v1:"):
        return value
    try:
        return _platform_private_cipher().decrypt(value[7:].encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def normalize_schema_name(value: str, fallback: str = "tenant") -> str:
    raw = (value or fallback or "tenant").strip().lower().replace("-", "_")
    raw = SCHEMA_RE.sub("_", raw)
    raw = re.sub(r"_+", "_", raw).strip("_")
    if not raw:
        raw = fallback or "tenant"
    if not re.match(r"^[a-z_]", raw):
        raw = f"t_{raw}"
    return raw[:63]


def normalize_membership_mobile(value):
    """Return a stable Iranian mobile key for organization membership checks."""
    digits = re.sub(r"\D", "", str(value or "").translate(str.maketrans(
        "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
    )))
    if digits.startswith("0098") and len(digits) == 14:
        digits = "0" + digits[4:]
    elif digits.startswith("98") and len(digits) == 12:
        digits = "0" + digits[2:]
    elif len(digits) == 10 and digits.startswith("9"):
        digits = "0" + digits
    return digits if len(digits) == 11 and digits.startswith("09") else ""


def _membership_user_phone(user_id):
    profile_phone = AccountProfile.objects.filter(user_id=user_id).values_list("phone", flat=True).first()
    if profile_phone:
        return profile_phone
    from django.contrib.auth import get_user_model
    return get_user_model().objects.filter(pk=user_id).values_list("username", flat=True).first() or ""


class Organization(TenantMixin):
    # django-tenants creates PostgreSQL schemas for new organizations. Existing
    # installations are bootstrapped by saas.0011 and bootstrap_tenant_schemas.
    auto_create_schema = True
    auto_drop_schema = False

    TYPE_WORKSHOP = "workshop"
    TYPE_SUPPLIER = "supplier"
    TYPE_WARRANTY = "warranty_company"
    TYPE_COURIER = "courier_company"
    TYPE_CHOICES = [
        (TYPE_WORKSHOP, "تعمیرگاه"),
        (TYPE_SUPPLIER, "تأمین‌کننده"),
        (TYPE_WARRANTY, "شرکت‌ها"),
        (TYPE_COURIER, "پیک"),
    ]
    STATUS_CHOICES = [
        ("pending", "در انتظار تأیید"),
        ("trial", "دوره آزمایشی"),
        ("active", "فعال"),
        ("suspended", "تعلیق‌شده"),
        ("closed", "بسته‌شده"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=180)
    slug = models.SlugField(max_length=190, unique=True, allow_unicode=True)
    organization_type = models.CharField(max_length=30, choices=TYPE_CHOICES, default=TYPE_WORKSHOP)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="owned_saas_organizations")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    national_id = models.CharField(max_length=20, blank=True)
    license_number = models.CharField(max_length=80, blank=True)
    province = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=80, blank=True)
    address = models.TextField(blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    sms_credit_balance_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    custom_domain = models.CharField(max_length=180, blank=True, unique=True, null=True)
    is_default = models.BooleanField(default=False, db_index=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "organization_type"],
                condition=models.Q(owner__isnull=False, status__in=["pending", "trial", "active"]),
                name="saas_unique_live_business_owner_type",
            ),
        ]
        verbose_name = "سازمان SaaS"
        verbose_name_plural = "سازمان‌های SaaS"

    @property
    def panel_enabled(self):
        return self.status in {"trial", "active"}

    def _save_on_public_schema(self, *args, **kwargs):
        if self.custom_domain == "":
            self.custom_domain = None
        if not getattr(self, "schema_name", ""):
            if self.is_default:
                self.schema_name = "iranfixit_default"
            else:
                base = normalize_schema_name(self.slug or self.name, f"tenant_{self.pk or self.public_id.hex[:8]}")
                if base == "public":
                    base = f"tenant_{self.public_id.hex[:8]}"
                candidate = base
                suffix = 2
                while type(self).objects.exclude(pk=self.pk).filter(schema_name=candidate).exists():
                    suffix_text = f"_{suffix}"
                    candidate = f"{base[:63-len(suffix_text)]}{suffix_text}"
                    suffix += 1
                self.schema_name = candidate
        super().save(*args, **kwargs)
        if self.is_default:
            type(self).objects.exclude(pk=self.pk).filter(is_default=True).update(is_default=False)

    def save(self, *args, **kwargs):
        """Always persist tenant metadata in the shared/public schema.

        Role-based subdomains intentionally execute requests inside the active
        workshop schema.  ``Organization`` itself is a shared tenant model and
        django-tenants refuses to update it from another tenant schema.  Moving
        only this save operation to ``public`` prevents membership and
        technician pages from failing while preserving the caller's schema.
        """
        public_schema = getattr(settings, "PUBLIC_SCHEMA_NAME", "public")
        current_schema = getattr(connection, "schema_name", public_schema)
        if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and current_schema != public_schema:
            try:
                from django_tenants.utils import schema_context
            except ImportError:  # pragma: no cover - local SQLite/tooling mode.
                return self._save_on_public_schema(*args, **kwargs)
            with schema_context(public_schema):
                return self._save_on_public_schema(*args, **kwargs)
        return self._save_on_public_schema(*args, **kwargs)

    def __str__(self):
        return self.name


class Domain(DomainMixin):
    class Meta:
        ordering = ["-is_primary", "domain"]
        verbose_name = "دامنه tenant"
        verbose_name_plural = "دامنه‌های tenant"

    def __str__(self):
        return self.domain


class AccountProfile(models.Model):
    ROLE_CHOICES = [
        ("individual", "کاربر عادی"),
        ("workshop_owner", "تعمیرگاه"),
        ("technician", "تعمیرکار"),
        ("supplier", "تأمین‌کننده"),
        ("warranty_company", "شرکت‌ها"),
        ("courier", "پیک"),
        ("workshop_staff", "کاربر داخلی تعمیرگاه"),
        ("platform_admin", "مالک SaaS"),
    ]
    STATUS_CHOICES = [
        ("pending", "در انتظار بررسی"),
        ("active", "فعال"),
        ("rejected", "رد شده"),
        ("suspended", "تعلیق شده"),
    ]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="saas_profile")
    public_role = models.CharField(max_length=30, choices=ROLE_CHOICES, default="individual", db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    phone = models.CharField(max_length=20, db_index=True)
    national_code = models.CharField(max_length=10, blank=True, validators=[NATIONAL_CODE_VALIDATOR])
    gender = models.CharField(max_length=20, blank=True)
    province = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=80, blank=True)
    address = models.TextField(blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    organization_name = models.CharField(max_length=180, blank=True)
    license_number = models.CharField(max_length=80, blank=True)
    license_image = models.ImageField(upload_to="saas/registrations/licenses/%Y/%m/", blank=True, null=True)
    expertise = models.CharField(max_length=260, blank=True)
    vehicle_plate = models.CharField(max_length=30, blank=True)
    verification_note = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    profile_image = models.ImageField(upload_to="saas/technicians/profiles/%Y/%m/", blank=True, null=True)
    profile_image_status = models.CharField(
        max_length=20,
        choices=[("none", "بدون تصویر"), ("pending", "در انتظار تأیید"), ("approved", "تأیید شده"), ("rejected", "رد شده")],
        default="none",
        db_index=True,
    )
    profile_image_submitted_at = models.DateTimeField(null=True, blank=True)
    profile_image_reviewed_at = models.DateTimeField(null=True, blank=True)
    profile_image_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_technician_profile_images"
    )
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="approved_saas_profiles")
    approved_at = models.DateTimeField(null=True, blank=True)
    must_change_password = models.BooleanField(default=False)
    can_view_private_inventory_prices = models.BooleanField(
        default=False,
        help_text="مجوز ویژه مشاهده قیمت‌های خرید و فروش خصوصی انبارها در حالت پشتیبانی.",
    )
    referral_balance_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    referred_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="referred_account_profiles",
        help_text="معرف ثبت‌شده حساب؛ پس از ثبت فقط توسط مدیریت قابل اصلاح است.",
    )
    referred_at = models.DateTimeField(null=True, blank=True)
    password_changed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "پروفایل حساب SaaS"
        verbose_name_plural = "پروفایل‌های حساب SaaS"

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        writes_phone = update_fields is None or "phone" in update_fields
        old_phone_key = ""
        if self.pk and writes_phone:
            old_phone = type(self).objects.filter(pk=self.pk).values_list("phone", flat=True).first()
            old_phone_key = normalize_membership_mobile(old_phone)
        if writes_phone:
            normalized_phone = normalize_membership_mobile(self.phone)
            if normalized_phone:
                self.phone = normalized_phone
        with transaction.atomic():
            result = super().save(*args, **kwargs)
            new_phone_key = normalize_membership_mobile(self.phone) if writes_phone else old_phone_key
            if self.pk and writes_phone and old_phone_key != new_phone_key:
                memberships = OrganizationMembership.objects.select_for_update().filter(user_id=self.user_id)
                for membership in memberships:
                    membership.phone_key = new_phone_key
                    membership.phone_unique_enforced = bool(new_phone_key)
                    membership.save(update_fields=["phone_key", "phone_unique_enforced", "updated_at"])
        return result

    @property
    def full_name(self):
        return self.user.get_full_name() or self.user.username

    @property
    def public_profile_image(self):
        if self.profile_image_status == "approved" and self.profile_image:
            return self.profile_image
        return None

    @property
    def needs_platform_approval(self):
        # عضویت‌ها پس از اعتبارسنجی موبایل فعال می‌شوند؛ فقط آماده‌سازی فضای کاری ممکن است در صف باشد.
        return False

    @property
    def can_participate_in_auction(self):
        return self.status == "active" and (self.metadata or {}).get("auction_access_enabled", True) is not False

    def approve(self, approved_by=None):
        self.status = "active"
        self.approved_by = approved_by
        self.approved_at = timezone.now()
        self.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])

    def __str__(self):
        return f"{self.full_name} - {self.get_public_role_display()}"


class OrganizationMembership(models.Model):
    ROLE_CHOICES = [
        ("owner", "مالک"),
        ("admin", "مدیر کل"),
        ("manager", "مدیر داخلی"),
        ("secretary", "منشی"),
        ("reception", "پذیرش"),
        ("accountant", "حسابدار"),
        ("technician", "تعمیرکار عضو"),
        ("parts_seller", "قطعه‌فروش"),
        ("courier", "پیک همکار"),
    ]
    STATUS_CHOICES = [
        ("active", "فعال"),
        ("pending", "در انتظار"),
        ("suspended", "تعلیق شده"),
        ("removed", "حذف شده"),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="organization_memberships")
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    phone_key = models.CharField(max_length=20, blank=True, default="", db_index=True)
    phone_unique_enforced = models.BooleanField(default=True, db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active", db_index=True)
    is_primary = models.BooleanField(default=True)
    is_internal_account = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_organization_memberships")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["organization", "role", "user__last_name", "user__first_name"]
        constraints = [
            models.UniqueConstraint(fields=["organization", "user"], name="saas_unique_org_member"),
            models.UniqueConstraint(
                fields=["organization", "phone_key"],
                condition=models.Q(phone_unique_enforced=True) & ~models.Q(phone_key=""),
                name="saas_unique_org_member_phone",
            ),
        ]
        verbose_name = "عضویت سازمان"
        verbose_name_plural = "عضویت‌های سازمان"

    def __str__(self):
        return f"{self.user} - {self.organization} - {self.get_role_display()}"

    def clean(self):
        super().clean()
        if self.role == "owner" and self.status == "active" and self.organization_id and self.user_id:
            owner_id = Organization.objects.filter(pk=self.organization_id).values_list("owner_id", flat=True).first()
            if owner_id and owner_id != self.user_id:
                raise ValidationError("عضویت مالک باید با مالک اصلی فضای کاری یکسان باشد.")

    def save(self, *args, **kwargs):
        previous = None
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "organization_id", "user_id", "phone_key"
            ).first()
        desired_phone = normalize_membership_mobile(_membership_user_phone(self.user_id)) if self.user_id else ""
        identity_changed = (
            previous is None
            or previous["organization_id"] != self.organization_id
            or previous["user_id"] != self.user_id
            or previous["phone_key"] != desired_phone
        )
        if identity_changed:
            if desired_phone and self.organization_id:
                other_memberships = type(self).objects.filter(
                    organization_id=self.organization_id
                ).exclude(pk=self.pk).values_list("user_id", "phone_key")
                member_rows = list(other_memberships)
                other_user_ids = [user_id for user_id, _ in member_rows]
                profile_phones = dict(AccountProfile.objects.filter(
                    user_id__in=other_user_ids
                ).values_list("user_id", "phone"))
                from django.contrib.auth import get_user_model
                usernames = dict(get_user_model().objects.filter(
                    pk__in=other_user_ids
                ).values_list("pk", "username"))
                for other_user_id, other_key in member_rows:
                    other_phone = normalize_membership_mobile(
                        other_key or profile_phones.get(other_user_id) or usernames.get(other_user_id)
                    )
                    if other_phone == desired_phone:
                        raise ValidationError("این شمارهٔ موبایل قبلاً برای کاربر دیگری در همین تعمیرگاه ثبت شده است.")
            self.phone_key = desired_phone
            self.phone_unique_enforced = bool(desired_phone)
        self.clean()
        if kwargs.get("update_fields") is not None and identity_changed:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"phone_key", "phone_unique_enforced"}
        return super().save(*args, **kwargs)


class WorkshopOutsourcePartner(models.Model):
    """Public, explicit relationship between two independent workshops.

    A partner workshop is never added as a member of the source tenant. This is
    deliberately separate from OrganizationMembership so accepting an outsource
    invitation cannot grant access to customers, finance or settings of the source
    workshop.
    """

    STATUS_CHOICES = [
        ("pending", "در انتظار پذیرش"),
        ("active", "فعال"),
        ("rejected", "رد شده"),
        ("disabled", "غیرفعال"),
    ]

    source_organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="outsource_partners_sent"
    )
    target_organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="outsource_partners_received"
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="workshop_outsource_invitations_sent",
    )
    responded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="workshop_outsource_invitations_answered",
    )
    invited_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source_organization", "target_organization"],
                name="saas_unique_outsource_partner_pair",
            ),
            models.CheckConstraint(
                condition=~models.Q(source_organization=models.F("target_organization")),
                name="saas_outsource_partner_not_self",
            ),
        ]
        ordering = ["-updated_at", "-id"]
        verbose_name = "تعمیرگاه همکار واسپاری"
        verbose_name_plural = "تعمیرگاه‌های همکار واسپاری"

    def __str__(self):
        return f"{self.source_organization} → {self.target_organization} ({self.get_status_display()})"


class WorkshopOutsourceJob(models.Model):
    """One repair intentionally shared with another workshop.

    The source Repair row remains inside the source tenant schema. Only the minimum
    snapshot required to perform the outsourced repair is stored in public schema.
    This avoids cross-schema foreign keys and prevents the target workshop from
    browsing unrelated source-tenant data.
    """

    STATUS_CHOICES = [
        ("sent", "ارسال شده"),
        ("working", "در حال تعمیر در تعمیرگاه همکار"),
        ("ready", "آماده و قیمت‌گذاری شده"),
        ("finalized", "تأیید نهایی تعمیرگاه مبدا"),
        ("cancelled", "لغو شده"),
    ]
    TARGET_RESULT_CHOICES = [
        ("", "ثبت نشده"),
        ("success", "تعمیر موفق"),
        ("failed", "تعمیر ناموفق"),
        ("no_action", "بدون اقدام"),
        ("partial", "نتیجه ترکیبی برای چند عیب"),
    ]
    SETTLEMENT_STATUS_CHOICES = [
        ("unpaid", "بدهی باز"),
        ("requested", "در انتظار تأیید دریافت مقصد"),
        ("settled", "تسویه شده"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    source_organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="outsource_jobs_sent"
    )
    target_organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="outsource_jobs_received"
    )
    source_schema_name = models.CharField(max_length=63, blank=True)
    target_schema_name = models.CharField(max_length=63, blank=True)
    source_repair_id = models.PositiveBigIntegerField(db_index=True)
    source_repair_code = models.CharField(max_length=40, db_index=True)
    target_repair_id = models.PositiveBigIntegerField(null=True, blank=True, db_index=True)
    source_issue_cost_id = models.PositiveBigIntegerField(null=True, blank=True)
    # IDs live in the source workshop's tenant schema, so this association must
    # be an ID snapshot rather than a cross-schema foreign key.
    source_issue_cost_ids = models.JSONField(default=list, blank=True)
    source_financial_transaction_id = models.PositiveBigIntegerField(null=True, blank=True)
    target_financial_transaction_id = models.PositiveBigIntegerField(null=True, blank=True)
    accounting_posted_at = models.DateTimeField(null=True, blank=True)

    customer_name = models.CharField(max_length=180, blank=True)
    customer_phone = models.CharField(max_length=20, blank=True)
    device_brand = models.CharField(max_length=100, blank=True)
    device_model = models.CharField(max_length=180, blank=True)
    device_imei = models.CharField(max_length=20, blank=True)
    reported_issue = models.TextField(blank=True)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="sent", db_index=True)
    target_result = models.CharField(max_length=20, choices=TARGET_RESULT_CHOICES, blank=True, default="")
    target_cost_toman = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    settlement_status = models.CharField(max_length=20, choices=SETTLEMENT_STATUS_CHOICES, default="unpaid", db_index=True)
    settlement_method = models.CharField(max_length=20, blank=True, default="")
    source_settlement_account_type = models.CharField(max_length=20, blank=True, default="")
    source_settlement_account_id = models.PositiveBigIntegerField(null=True, blank=True)
    target_settlement_account_type = models.CharField(max_length=20, blank=True, default="")
    target_settlement_account_id = models.PositiveBigIntegerField(null=True, blank=True)
    source_settlement_transaction_id = models.PositiveBigIntegerField(null=True, blank=True)
    target_settlement_transaction_id = models.PositiveBigIntegerField(null=True, blank=True)
    source_profit_toman = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    target_note = models.TextField(blank=True)
    source_note = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="workshop_outsource_jobs_created",
    )
    target_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="workshop_outsource_jobs_target_updated",
    )
    settlement_requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="workshop_outsource_settlements_requested",
    )
    settlement_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="workshop_outsource_settlements_confirmed",
    )
    source_finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="workshop_outsource_jobs_finalized",
    )
    accepted_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    finalized_at = models.DateTimeField(null=True, blank=True)
    settlement_requested_at = models.DateTimeField(null=True, blank=True)
    settlement_completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source_organization", "source_repair_id"],
                condition=~models.Q(status="cancelled"),
                name="saas_one_live_outsource_job_per_repair",
            ),
            models.CheckConstraint(
                condition=~models.Q(source_organization=models.F("target_organization")),
                name="saas_outsource_job_not_self",
            ),
            models.UniqueConstraint(
                fields=["target_organization", "target_repair_id"],
                condition=models.Q(target_repair_id__isnull=False),
                name="saas_out_tgt_repair_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=["target_organization", "status", "updated_at"], name="saas_out_tgt_status_idx"),
            models.Index(fields=["source_organization", "status", "updated_at"], name="saas_out_src_status_idx"),
        ]
        ordering = ["-updated_at", "-id"]
        verbose_name = "واسپاری تعمیر"
        verbose_name_plural = "واسپاری‌های تعمیر"

    @staticmethod
    def _redact_shared_text(value, *, max_length=3000):
        text = " ".join(str(value or "").replace("\r", " ").split())
        if not text:
            return ""
        text = re.sub(r"(?<!\d)(?:\+?98|0098|0)?9\d{9}(?!\d)", "[موبایل حذف شد]", text)
        text = re.sub(
            r"(?<!\d)(\d{12,20})(?!\d)",
            lambda match: f"***{match.group(1)[-6:]}",
            text,
        )
        return text[:max_length]

    @classmethod
    def _technical_summary(cls, value):
        allowed_labels = ("عیب اعلام شده", "وضعیت ظاهری", "لوازم جانبی")
        rows = []
        for raw_line in str(value or "").splitlines():
            label, sep, item = raw_line.partition(":")
            label = label.strip()
            if sep and label in allowed_labels and item.strip():
                cleaned = cls._redact_shared_text(item, max_length=1200)
                if cleaned:
                    rows.append(f"{label}: {cleaned}")
        if rows:
            return "\n".join(rows)[:3000]
        safe = cls._redact_shared_text(value, max_length=3000)
        # A new structured job should never contain the entire Repair.problem
        # blob. If an unstructured value looks like that legacy blob, discard it
        # rather than copying source-tenant financial/intake metadata.
        forbidden_labels = (
            "شناسه دستگاه:", "مبلغ بیعانه:", "هزینه تقریبی", "ثبت‌کننده قبض:",
            "تاریخ پذیرش:", "نوع قبض:",
        )
        if any(label in safe for label in forbidden_labels):
            return "شرح فنی قدیمی نیازمند بازبینی تعمیرگاه مبدا است."
        return safe

    def save(self, *args, **kwargs):
        errors = {}
        if self.status not in {value for value, _label in self.STATUS_CHOICES}:
            errors["status"] = "وضعیت واسپاری معتبر نیست."
        if self.target_result not in {value for value, _label in self.TARGET_RESULT_CHOICES}:
            errors["target_result"] = "نتیجه تعمیر ثبت‌شده معتبر نیست."
        if self.settlement_status not in {value for value, _label in self.SETTLEMENT_STATUS_CHOICES}:
            errors["settlement_status"] = "وضعیت تسویه واسپاری معتبر نیست."
        if self.settlement_method not in {"", "cash", "card", "transfer"}:
            errors["settlement_method"] = "روش تسویه واسپاری معتبر نیست."
        settlement_account_type = {"cash": "cash_box", "card": "card_reader", "transfer": "bank"}.get(self.settlement_method)
        if self.settlement_status in {"requested", "settled"} and (
            not settlement_account_type
            or self.source_settlement_account_type != settlement_account_type
            or not self.source_settlement_account_id
        ):
            errors["settlement_status"] = "برای درخواست تسویه، روش و حساب پرداخت معتبر تعمیرگاه مبدا لازم است."
        if self.settlement_status == "settled" and (
            self.target_settlement_account_type != settlement_account_type
            or not self.target_settlement_account_id
            or not self.source_settlement_transaction_id
            or not self.target_settlement_transaction_id
            or not self.settlement_completed_at
        ):
            errors["settlement_status"] = "تسویه نهایی باید حساب دریافت و هر دو سند مالی را داشته باشد."
        if not self.source_organization_id or not self.target_organization_id:
            errors["source_organization"] = "تعمیرگاه مبدا و مقصد باید مشخص باشند."
        elif self.source_organization_id == self.target_organization_id:
            errors["target_organization"] = "تعمیرگاه مقصد باید با مبدا متفاوت باشد."
        else:
            workshop_ids = set(Organization.objects.filter(
                pk__in=[self.source_organization_id, self.target_organization_id],
                organization_type=Organization.TYPE_WORKSHOP,
            ).values_list("pk", flat=True))
            if workshop_ids != {self.source_organization_id, self.target_organization_id}:
                errors["target_organization"] = "واسپاری فقط بین دو سازمان از نوع تعمیرگاه مجاز است."
        if not self.source_repair_id or int(self.source_repair_id or 0) <= 0:
            errors["source_repair_id"] = "شناسه پرونده مبدا معتبر نیست."
        target_cost = Decimal(self.target_cost_toman or 0)
        source_profit = Decimal(self.source_profit_toman or 0)
        if target_cost < 0:
            errors["target_cost_toman"] = "هزینه واسپاری نمی‌تواند منفی باشد."
        if source_profit < 0:
            errors["source_profit_toman"] = "سود/هزینه مبدا نمی‌تواند منفی باشد."
        if self.status in {"ready", "finalized"} and not self.target_result:
            errors["target_result"] = "برای آماده‌سازی یا نهایی‌کردن واسپاری، نتیجه تعمیر باید مشخص باشد."
        if self.target_result in {"success", "partial"} and self.status in {"ready", "finalized"} and target_cost <= 0:
            errors["target_cost_toman"] = "برای تعمیر موفق، مبلغ خدمات تعمیرگاه مقصد باید بیشتر از صفر باشد."
        if self.target_result in {"failed", "no_action"} and target_cost != 0:
            errors["target_cost_toman"] = "برای تعمیر ناموفق یا بدون اقدام، مبلغ خدمات مقصد باید صفر باشد."
        if errors:
            raise ValidationError(errors)

        # Public/shared schema is intentionally data-minimized. These fields are
        # privacy invariants, not presentation conventions.
        self.customer_name = "مشتری تعمیرگاه مبدا"
        self.customer_phone = ""
        raw_identifier = str(self.device_imei or "").strip()
        if raw_identifier and "***" not in raw_identifier:
            suffix = raw_identifier[-6:] if len(raw_identifier) > 6 else raw_identifier
            prefix = "IMEI" if raw_identifier.isdigit() and len(raw_identifier) >= 14 else "ID"
            self.device_imei = f"{prefix}:***{suffix}"[:20]
        self.reported_issue = self._technical_summary(self.reported_issue)
        self.source_note = self._redact_shared_text(self.source_note, max_length=3000)
        self.target_note = self._redact_shared_text(self.target_note, max_length=3000)

        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            kwargs["update_fields"] = set(update_fields) | {
                "customer_name", "customer_phone", "device_imei", "reported_issue",
                "source_note", "target_note",
            }
        super().save(*args, **kwargs)

    @property
    def final_customer_amount(self):
        return (self.target_cost_toman or Decimal("0")) + (self.source_profit_toman or Decimal("0"))

    def __str__(self):
        return f"{self.source_repair_code}: {self.source_organization} → {self.target_organization}"


class WorkshopOutsourceIssue(models.Model):
    """Auditable per-defect bridge between two isolated workshop schemas."""

    RESULT_CHOICES = [
        ("", "در انتظار نتیجه"),
        ("success", "تعمیر موفق"),
        ("failed", "تعمیر ناموفق"),
        ("no_action", "بدون اقدام"),
    ]

    job = models.ForeignKey(WorkshopOutsourceJob, on_delete=models.CASCADE, related_name="issue_items")
    source_issue_cost_id = models.PositiveBigIntegerField(db_index=True)
    target_issue_cost_id = models.PositiveBigIntegerField(null=True, blank=True, db_index=True)
    title = models.CharField(max_length=200)
    target_result = models.CharField(max_length=16, choices=RESULT_CHOICES, blank=True, default="", db_index=True)
    target_cost_toman = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    target_note = models.TextField(blank=True)
    target_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="workshop_outsource_issues_updated",
    )
    target_updated_at = models.DateTimeField(null=True, blank=True)
    source_labor_toman = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    source_note = models.TextField(blank=True)
    source_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="workshop_outsource_issues_confirmed",
    )
    source_confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["job", "source_issue_cost_id"], name="saas_out_issue_src_uniq"),
        ]
        indexes = [
            models.Index(fields=["job", "target_result", "id"], name="saas_out_issue_result_idx"),
        ]
        ordering = ["id"]
        verbose_name = "عیب واسپاری"
        verbose_name_plural = "عیب‌های واسپاری"

    def clean(self):
        super().clean()
        if self.target_result not in {value for value, _label in self.RESULT_CHOICES}:
            raise ValidationError({"target_result": "نتیجه این عیب معتبر نیست."})
        if self.target_cost_toman < 0 or self.source_labor_toman < 0:
            raise ValidationError("هزینه مقصد و اجرت مبدأ نمی‌توانند منفی باشند.")
        if self.target_result == "success" and self.target_cost_toman <= 0:
            raise ValidationError({"target_cost_toman": "برای عیب موفق، هزینه مقصد باید بیشتر از صفر باشد."})
        if self.target_result in {"failed", "no_action"} and self.target_cost_toman != 0:
            raise ValidationError({"target_cost_toman": "برای عیب ناموفق یا بدون اقدام، هزینه مقصد باید صفر باشد."})


class CourierDeliveryMission(models.Model):
    """Public cross-tenant delivery job created after a repair/courier payment succeeds.

    Repair rows live inside workshop schemas, while courier accounts are public SaaS
    identities and may serve several workshops.  Keeping the dispatch record here
    avoids illegal cross-schema foreign keys and gives the courier panel one queue.
    """

    STATUS_CHOICES = [
        ("payment_pending", "در انتظار پرداخت مشتری"),
        ("available", "آماده پذیرش پیک"),
        ("accepted", "پذیرفته‌شده توسط پیک"),
        ("picked_up", "تحویل از تعمیرگاه به پیک"),
        ("delivered", "تحویل به مشتری"),
        ("cancelled", "لغوشده"),
    ]
    PAYMENT_STATUS_CHOICES = [
        ("pending", "در انتظار پرداخت"),
        ("paid", "پرداخت شده"),
        ("failed", "ناموفق"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    workshop = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="courier_delivery_missions")
    repair_id = models.PositiveBigIntegerField(db_index=True)
    repair_code = models.CharField(max_length=40, db_index=True)
    customer_name = models.CharField(max_length=180, blank=True)
    customer_phone = models.CharField(max_length=20, blank=True)
    destination_province = models.CharField(max_length=80, blank=True)
    destination_city = models.CharField(max_length=80, blank=True)
    destination_address = models.TextField(blank=True)
    destination_latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    destination_longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    repair_amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    courier_fee_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_paid_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    payment_status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default="pending", db_index=True)
    payment_reference = models.CharField(max_length=180, blank=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default="payment_pending", db_index=True)
    assigned_courier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="courier_delivery_missions",
    )
    terms_accepted_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    picked_up_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["workshop", "repair_id"], name="saas_unique_delivery_mission_repair"),
        ]
        indexes = [
            models.Index(fields=["status", "payment_status"], name="saas_courier_status_idx"),
            models.Index(fields=["assigned_courier", "status"], name="saas_courier_user_idx"),
        ]
        verbose_name = "مأموریت تحویل پیک"
        verbose_name_plural = "مأموریت‌های تحویل پیک"

    @property
    def courier_name(self):
        if not self.assigned_courier_id:
            return ""
        return self.assigned_courier.get_full_name() or self.assigned_courier.username

    def __str__(self):
        return f"{self.repair_code} - {self.get_status_display()}"


class ProductModule(models.Model):
    CATEGORY_CHOICES = [
        ("operations", "عملیات تعمیرگاه"),
        ("sales", "فروش و درآمد"),
        ("customer", "تجربه مشتری"),
        ("automation", "اتوماسیون"),
        ("platform", "زیرساخت و توسعه"),
    ]

    name = models.CharField(max_length=120)
    code = models.SlugField(max_length=80, unique=True)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default="operations")
    description = models.CharField(max_length=280, blank=True)
    icon = models.CharField(max_length=50, blank=True, default="box")
    monthly_price_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    is_core = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category", "sort_order", "name"]
        verbose_name = "ماژول محصول"
        verbose_name_plural = "ماژول‌های محصول"

    @property
    def annual_price_toman(self):
        return (Decimal(self.monthly_price_toman or 0) * Decimal("12")).quantize(Decimal("1"))

    def __str__(self):
        return self.name


class SubscriptionPlan(models.Model):
    PERIOD_CHOICES = [("monthly", "ماهانه"), ("quarterly", "سه‌ماهه"), ("yearly", "سالانه")]

    name = models.CharField(max_length=120)
    code = models.SlugField(max_length=80, unique=True)
    period = models.CharField(max_length=20, choices=PERIOD_CHOICES, default="monthly")
    price_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    duration_months = models.PositiveIntegerField(default=12, help_text="مدت اعتبار پلن از زمان فعال‌سازی")
    discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)], help_text="درصد تخفیف فروش پلن بین صفر تا صد")
    trial_days = models.PositiveIntegerField(default=14)
    max_internal_users = models.PositiveIntegerField(default=3)
    max_technicians = models.PositiveIntegerField(default=2)
    max_repairs_per_month = models.PositiveIntegerField(default=100)
    storage_mb = models.PositiveIntegerField(default=1024)
    sms_quota = models.PositiveIntegerField(default=0)
    allow_parts_market = models.BooleanField(default=True)
    allow_auction = models.BooleanField(default=True)
    allow_accounting = models.BooleanField(default=True)
    allow_api = models.BooleanField(default=False)
    allow_custom_domain = models.BooleanField(default=False)
    tagline = models.CharField(max_length=180, blank=True)
    badge_text = models.CharField(max_length=60, blank=True)
    is_featured = models.BooleanField(default=False)
    is_public = models.BooleanField(default=True)
    modules = models.ManyToManyField(ProductModule, through="PlanModule", related_name="plans", blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "price_toman"]
        verbose_name = "پلن اشتراک"
        verbose_name_plural = "پلن‌های اشتراک"

    @property
    def effective_price_toman(self):
        discount = min(max(Decimal(self.discount_percent or 0), Decimal("0")), Decimal("100"))
        return (Decimal(self.price_toman or 0) * (Decimal("100") - discount) / Decimal("100")).quantize(Decimal("1"))

    @property
    def duration_label(self):
        return f"{self.duration_months} ماهه"

    def __str__(self):
        return self.name


class PlanModule(models.Model):
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.CASCADE, related_name="module_accesses")
    module = models.ForeignKey(ProductModule, on_delete=models.CASCADE, related_name="plan_accesses")
    included = models.BooleanField(default=True)
    quota_label = models.CharField(max_length=100, blank=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "module__sort_order", "module__name"]
        constraints = [
            models.UniqueConstraint(fields=["plan", "module"], name="saas_unique_plan_module"),
        ]
        verbose_name = "امکان پلن"
        verbose_name_plural = "امکانات پلن‌ها"

    def __str__(self):
        return f"{self.plan} - {self.module}"


class DiscountCode(models.Model):
    TYPE_CHOICES = [("percent", "درصدی"), ("fixed", "مبلغ ثابت")]
    SCOPE_CHOICES = [("all", "پلن و ماژول"), ("plan", "فقط پلن"), ("module", "فقط ماژول")]

    code = models.CharField(max_length=40, unique=True, db_index=True)
    discount_type = models.CharField(max_length=12, choices=TYPE_CHOICES, default="percent")
    value = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    scope = models.CharField(max_length=12, choices=SCOPE_CHOICES, default="all")
    minimum_purchase_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    max_uses = models.PositiveIntegerField(default=0, help_text="صفر یعنی بدون محدودیت")
    use_count = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_discount_codes")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper()
        super().save(*args, **kwargs)

    def amount_for(self, subtotal, purchase_scope):
        subtotal = max(Decimal(subtotal or 0), Decimal("0"))
        now = timezone.now()
        if not self.is_active or self.starts_at > now or self.ends_at < now:
            return Decimal("0")
        if self.scope not in {"all", purchase_scope}:
            return Decimal("0")
        if self.max_uses and self.use_count >= self.max_uses:
            return Decimal("0")
        if subtotal < Decimal(self.minimum_purchase_toman or 0):
            return Decimal("0")
        if self.discount_type == "percent":
            percent = min(max(Decimal(self.value or 0), Decimal("0")), Decimal("100"))
            amount = subtotal * percent / Decimal("100")
        else:
            amount = Decimal(self.value or 0)
        return min(max(amount.quantize(Decimal("1")), Decimal("0")), subtotal)

    def __str__(self):
        return self.code


class ReferralProgramSetting(models.Model):
    reward_percent = models.DecimalField(max_digits=5, decimal_places=2, default=10, validators=[MinValueValidator(0), MaxValueValidator(100)])
    is_active = models.BooleanField(default=True)
    signup_reward_enabled = models.BooleanField(default=False)
    signup_reward_toman = models.DecimalField(max_digits=14, decimal_places=0, default=0, validators=[MinValueValidator(0)])
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)


class ReferralSignupReward(models.Model):
    """One-time, auditable referral credit after verified account registration."""

    referred_profile = models.OneToOneField(
        "AccountProfile",
        on_delete=models.PROTECT,
        related_name="signup_referral_reward",
    )
    referrer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="signup_referral_rewards",
    )
    reward_toman = models.DecimalField(max_digits=14, decimal_places=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "پاداش ثبت‌نام معرف"
        verbose_name_plural = "پاداش‌های ثبت‌نام معرف"

    def __str__(self):
        return f"{self.referrer_id} → {self.referred_profile_id}: {self.reward_toman} تومان"


class Subscription(models.Model):
    STATUS_CHOICES = [
        ("trial", "آزمایشی"),
        ("active", "فعال"),
        ("past_due", "سررسید گذشته"),
        ("expired", "منقضی"),
        ("cancelled", "لغوشده"),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="subscriptions")
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name="subscriptions")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="trial", db_index=True)
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField()
    auto_renew = models.BooleanField(default=False)
    amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-ends_at"]
        verbose_name = "اشتراک"
        verbose_name_plural = "اشتراک‌ها"

    @property
    def is_usable(self):
        return self.status in {"trial", "active"} and self.ends_at >= timezone.now()

    def __str__(self):
        return f"{self.organization} - {self.plan}"


class OrganizationModuleSubscription(models.Model):
    STATUS_CHOICES = [
        ("active", "فعال"),
        ("pending_payment", "در انتظار پرداخت"),
        ("expired", "منقضی"),
        ("cancelled", "لغوشده"),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="module_subscriptions")
    module = models.ForeignKey(ProductModule, on_delete=models.PROTECT, related_name="organization_subscriptions")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active", db_index=True)
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField(null=True, blank=True)
    amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    purchased_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="purchased_saas_modules")
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["module__sort_order", "module__name"]
        constraints = [
            models.UniqueConstraint(fields=["organization", "module"], name="saas_unique_org_module_subscription"),
        ]
        verbose_name = "اشتراک ماژول سازمان"
        verbose_name_plural = "اشتراک ماژول‌های سازمان"

    @property
    def is_usable(self):
        return self.status == "active" and (not self.ends_at or self.ends_at >= timezone.now())

    def __str__(self):
        return f"{self.organization} - {self.module}"


class SubscriptionRenewalReminder(models.Model):
    SOURCE_CHOICES = [("subscription", "اشتراک پنل"), ("module", "ماژول زمان‌دار")]
    STATUS_CHOICES = [("pending", "در انتظار"), ("sent", "ارسال شد"), ("skipped", "بدون شماره"), ("failed", "ناموفق")]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="renewal_reminders")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="subscription_renewal_reminders")
    source_type = models.CharField(max_length=20, choices=SOURCE_CHOICES, db_index=True)
    source_id = models.CharField(max_length=80, db_index=True)
    source_label = models.CharField(max_length=180)
    expires_at = models.DateTimeField(db_index=True)
    fingerprint = models.CharField(max_length=180, unique=True)
    phone = models.CharField(max_length=20, blank=True)
    message = models.CharField(max_length=500)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    provider_message_id = models.CharField(max_length=160, blank=True)
    error = models.CharField(max_length=500, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["organization", "status", "expires_at"], name="saas_renew_org_status_idx")]
        verbose_name = "یادآوری تمدید"
        verbose_name_plural = "یادآوری‌های تمدید"

    def __str__(self):
        return f"{self.organization} - {self.source_label}"


class PlatformCatalogItem(models.Model):
    TYPE_CHOICES = [
        ("device_type", "نوع دستگاه"),
        ("device_brand", "برند دستگاه"),
        ("device_model", "مدل دستگاه"),
        ("customer_issue", "لیست عیوب"),
        ("accessory", "لیست لوازم جانبی"),
        ("device_color", "لیست رنگ‌ها"),
        ("part_category", "دسته قطعات"),
        ("part_item", "قطعات قابل انتخاب"),
        ("part_quality", "کیفیت قطعه"),
        ("part_feature", "ویژگی فیزیکی قطعه"),
    ]

    item_type = models.CharField(max_length=30, choices=TYPE_CHOICES, db_index=True)
    canonical_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    canonical_key = models.CharField(max_length=240, null=True, blank=True, unique=True)
    normalized_name = models.CharField(max_length=180, blank=True, db_index=True)
    name = models.CharField(max_length=160)
    code = models.SlugField(max_length=120, blank=True, allow_unicode=True)
    category = models.CharField(max_length=120, blank=True, help_text="برای عیوب، نام گروه مثل صفحه‌نمایش یا باتری را وارد کنید.")
    parent_name = models.CharField(max_length=160, blank=True, help_text="برای مدل گوشی، نام برند مادر را وارد کنید.")
    parent = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="children",
        help_text="مرجع پایدار والد؛ parent_name برای سازگاری قدیمی نگه داشته شده است.",
    )
    part_quality = models.CharField(max_length=120, blank=True)
    physical_features = models.CharField(max_length=240, blank=True)
    compatible_brands = models.CharField(max_length=300, blank=True)
    compatible_models = models.CharField(max_length=500, blank=True)
    has_color_variant = models.BooleanField(default=False)
    color_options = models.CharField(max_length=240, blank=True)
    factory_model_name = models.CharField(max_length=180, blank=True)
    image_file = models.FileField(upload_to="catalog/device-models/", blank=True)
    image_url = models.URLField(blank=True)
    seo_title = models.CharField(max_length=180, blank=True)
    seo_description = models.CharField(max_length=320, blank=True)
    seo_keywords = models.CharField(max_length=320, blank=True)
    seo_local_focus = models.CharField(max_length=260, blank=True)
    description = models.CharField(max_length=280, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True, db_index=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["item_type", "category", "sort_order", "name"]
        constraints = [
            models.UniqueConstraint(fields=["item_type", "name", "category", "parent_name"], name="saas_unique_platform_catalog_item"),
            models.UniqueConstraint(
                fields=["code"],
                condition=models.Q(item_type="part_item") & ~models.Q(code=""),
                name="saas_unique_master_part_sku",
            ),
        ]
        verbose_name = "آیتم مرکز کنترل"
        verbose_name_plural = "مرکز کنترل سامانه"

    def __str__(self):
        return f"{self.get_item_type_display()} - {self.name}"

    def save(self, *args, **kwargs):
        from saas.analytics.catalog import canonical_key_for, normalize_catalog_text

        self.normalized_name = normalize_catalog_text(self.name)
        parent_name_changed = False
        if self.parent_id and not self.parent_name:
            self.parent_name = self.parent.name
            parent_name_changed = True
        if not self.canonical_key:
            parent_key = getattr(self.parent, "canonical_key", "") if self.parent_id else ""
            candidate = canonical_key_for(self.item_type, self.name, parent_key=parent_key or "")
            if not type(self).objects.exclude(pk=self.pk).filter(canonical_key=candidate).exists():
                self.canonical_key = candidate
            else:
                self.canonical_key = None
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            kwargs["update_fields"] = set(update_fields) | {"normalized_name", "canonical_key"}
            if parent_name_changed:
                kwargs["update_fields"].add("parent_name")
        super().save(*args, **kwargs)

    @property
    def image_src(self):
        if self.image_file:
            try:
                return self.image_file.url
            except Exception:
                pass
        return self.image_url

    @property
    def sku_master(self):
        return self.code if self.item_type == "part_item" else ""


class PlatformTacIdentity(models.Model):
    """Shared TAC-to-model identity used by every workshop."""

    SOURCE_CHOICES = [
        ("external", "Alpha IMEICheck API"),
        ("manual", "تایید دستی سوپرادمین"),
        ("catalog", "مخزن مرکزی"),
        ("history", "سابقه پذیرش"),
        ("pending_review", "در انتظار بررسی"),
    ]

    tac = models.CharField(max_length=8, unique=True, db_index=True)
    model_item = models.ForeignKey(
        PlatformCatalogItem,
        on_delete=models.PROTECT,
        related_name="tac_identities",
        limit_choices_to={"item_type": "device_model"},
    )
    sample_imei = models.CharField(max_length=15, blank=True, db_index=True)
    technical_model = models.CharField(max_length=180, blank=True)
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default="history", db_index=True)
    lookup_count = models.PositiveIntegerField(default=0)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_seen_at", "tac"]
        verbose_name = "شناسه TAC مرکزی"
        verbose_name_plural = "بانک TAC مرکزی"

    @property
    def brand(self):
        return self.model_item.parent_name

    @property
    def marketing_name(self):
        return self.model_item.name

    def __str__(self):
        return f"{self.tac} - {self.brand} {self.marketing_name}"


class PlatformImeiIdentity(models.Model):
    """Shared full IMEI observation linked to the canonical device catalog."""

    SOURCE_CHOICES = PlatformTacIdentity.SOURCE_CHOICES

    imei = models.CharField(max_length=15, unique=True, db_index=True)
    tac = models.ForeignKey(
        PlatformTacIdentity,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="imei_identities",
    )
    model_item = models.ForeignKey(
        PlatformCatalogItem,
        on_delete=models.PROTECT,
        related_name="imei_identities",
        limit_choices_to={"item_type": "device_model"},
    )
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default="history", db_index=True)
    lookup_count = models.PositiveIntegerField(default=0)
    last_organization = models.ForeignKey(
        Organization,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="observed_platform_imeis",
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_seen_at", "imei"]
        verbose_name = "شناسه IMEI مرکزی"
        verbose_name_plural = "بانک IMEI مرکزی"

    @property
    def brand(self):
        return self.model_item.parent_name

    @property
    def marketing_name(self):
        return self.model_item.name

    def __str__(self):
        return f"{self.imei} - {self.brand} {self.marketing_name}"


class PlatformRepairObservation(models.Model):
    """PII-free, cross-tenant repair-price fact stored in the public schema."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="repair_price_observations")
    tenant_schema = models.CharField(max_length=63)
    canonical_brand = models.ForeignKey(
        PlatformCatalogItem, on_delete=models.PROTECT, null=True, blank=True,
        related_name="brand_repair_observations", limit_choices_to={"item_type": "device_brand"},
    )
    canonical_model = models.ForeignKey(
        PlatformCatalogItem, on_delete=models.PROTECT, null=True, blank=True,
        related_name="model_repair_observations", limit_choices_to={"item_type": "device_model"},
    )
    canonical_issue = models.ForeignKey(
        PlatformCatalogItem, on_delete=models.PROTECT, null=True, blank=True,
        related_name="issue_repair_observations", limit_choices_to={"item_type": "customer_issue"},
    )
    source_repair_id = models.BigIntegerField()
    source_issue_id = models.BigIntegerField()
    observation_key = models.CharField(max_length=150, unique=True)
    gross_price = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    net_price = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    part_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    labor_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    shop_profit = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    extra_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    currency_unit = models.CharField(max_length=12, default="toman")
    part_quality = models.CharField(max_length=20, blank=True, db_index=True)
    province = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=80, blank=True)
    repair_status = models.CharField(max_length=20, blank=True)
    repair_result = models.CharField(max_length=20, blank=True)
    is_colleague = models.BooleanField(default=True)
    is_eligible = models.BooleanField(default=False, db_index=True)
    occurred_at = models.DateTimeField(db_index=True)
    source_updated_at = models.DateTimeField(null=True, blank=True)
    analytics_schema_version = models.PositiveSmallIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-occurred_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["tenant_schema", "source_issue_id"], name="saas_obs_tenant_issue_uniq"),
        ]
        indexes = [
            models.Index(fields=["canonical_model", "canonical_issue", "occurred_at"], name="saas_obs_model_issue_dt"),
            models.Index(fields=["canonical_brand", "occurred_at"], name="saas_obs_brand_dt"),
            models.Index(fields=["canonical_issue", "occurred_at"], name="saas_obs_issue_dt"),
            models.Index(fields=["province", "city", "occurred_at"], name="saas_obs_location_dt"),
            models.Index(fields=["is_eligible", "occurred_at"], name="saas_obs_eligible_dt"),
        ]
        verbose_name = "مشاهده قیمت تعمیر"
        verbose_name_plural = "مشاهدات مرکزی قیمت تعمیر"

    def __str__(self):
        return self.observation_key


class MasterItemAdoption(models.Model):
    """Price-free aggregate showing which organizations use a master item."""

    master_item = models.ForeignKey(
        PlatformCatalogItem,
        on_delete=models.CASCADE,
        related_name="inventory_adoptions",
        limit_choices_to={"item_type": "part_item"},
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="master_item_adoptions",
    )
    is_active = models.BooleanField(default=True, db_index=True)
    selected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="selected_master_inventory_items",
    )
    first_selected_at = models.DateTimeField(auto_now_add=True)
    last_selected_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_selected_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["master_item", "organization"],
                name="saas_unique_master_item_adoption",
            ),
        ]
        verbose_name = "استفاده سازمان از کالای مرجع"
        verbose_name_plural = "استفاده سازمان‌ها از کالاهای مرجع"


class PlatformAdvertisement(models.Model):
    TARGET_CHOICES = [
        ("workshop", "پنل تعمیرگاه"),
        ("supplier", "پنل تأمین‌کننده"),
        ("all", "همه پنل‌ها"),
    ]
    DISPLAY_PAGE_CHOICES = [
        ("dashboard", "داشبورد"),
        ("reception", "صفحه پذیرش"),
        ("parts", "درخواست‌های قطعه"),
        ("catalog", "کاتالوگ امکانات"),
        ("workshops", "تعمیرگاه‌های همکار"),
        ("all", "همه صفحات پنل"),
    ]

    title = models.CharField(max_length=120)
    body = models.CharField(max_length=280)
    image = models.ImageField(upload_to="platform/advertisements/%Y/%m/", blank=True, null=True)
    cta_text = models.CharField(max_length=50, blank=True)
    cta_url = models.CharField(max_length=260, blank=True)
    target = models.CharField(max_length=20, choices=TARGET_CHOICES, default="workshop", db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField(null=True, blank=True)
    priority = models.PositiveIntegerField(default=0)
    display_page = models.CharField(max_length=20, choices=DISPLAY_PAGE_CHOICES, default="dashboard", db_index=True)
    dismiss_after_seconds = models.PositiveIntegerField(default=10, help_text="بعد از چند ثانیه Toast تبلیغ از صفحه حذف شود.")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_platform_ads")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-priority", "-created_at"]
        verbose_name = "تبلیغ پنل"
        verbose_name_plural = "تبلیغات پنل"

    @property
    def is_live(self):
        now = timezone.now()
        return self.is_active and self.starts_at <= now and (not self.ends_at or self.ends_at >= now)

    def __str__(self):
        return self.title


class PlatformAdvertisementClick(models.Model):
    DAYPART_CHOICES = [
        ("morning", "صبح"),
        ("afternoon", "ظهر"),
        ("evening", "عصر"),
        ("night", "شب"),
    ]

    advertisement = models.ForeignKey(PlatformAdvertisement, on_delete=models.CASCADE, related_name="clicks")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="platform_ad_clicks")
    organization = models.ForeignKey(Organization, on_delete=models.SET_NULL, null=True, blank=True, related_name="platform_ad_clicks")
    target = models.CharField(max_length=20, blank=True, db_index=True)
    display_page = models.CharField(max_length=20, blank=True, db_index=True)
    province = models.CharField(max_length=120, blank=True, db_index=True)
    city = models.CharField(max_length=120, blank=True, db_index=True)
    hour = models.PositiveSmallIntegerField(default=0, db_index=True)
    daypart = models.CharField(max_length=20, choices=DAYPART_CHOICES, default="morning", db_index=True)
    url = models.CharField(max_length=300, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "کلیک تبلیغ"
        verbose_name_plural = "کلیک‌های تبلیغات"

    def __str__(self):
        return f"{self.advertisement_id} - {self.created_at:%Y-%m-%d %H:%M}"


class SaasPurchaseInvoice(models.Model):
    STATUS_CHOICES = [
        ("draft", "پیش‌نویس"),
        ("pending_payment", "در انتظار پرداخت"),
        ("paid", "پرداخت‌شده"),
        ("manual_approved", "تأیید دستی"),
        ("cancelled", "لغوشده"),
    ]
    KIND_CHOICES = [
        ("module", "خرید ماژول"),
        ("module_bundle", "خرید چند ماژول"),
        ("annual_panel", "ارتقای پنل سالانه"),
        ("sms_topup", "شارژ پیامک"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="saas_purchase_invoices")
    module = models.ForeignKey(ProductModule, on_delete=models.PROTECT, null=True, blank=True, related_name="purchase_invoices")
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, null=True, blank=True, related_name="purchase_invoices")
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default="module", db_index=True)
    title = models.CharField(max_length=180)
    subtotal_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    tax_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    tax_amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    discount_code = models.ForeignKey("DiscountCode", on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices")
    discount_amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    discount_redeemed_at = models.DateTimeField(null=True, blank=True)
    referral_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="referred_saas_invoices")
    referral_reward_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    referral_reward_credited_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending_payment", db_index=True)
    purchased_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="saas_purchase_invoices")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="approved_saas_purchase_invoices")
    paid_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    gateway_code = models.CharField(max_length=20, blank=True)
    tracking_code = models.CharField(max_length=120, blank=True)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "فاکتور خرید SaaS"
        verbose_name_plural = "فاکتورهای خرید SaaS"

    @property
    def is_settled(self):
        return self.status in {"paid", "manual_approved"}

    def __str__(self):
        return f"{self.organization} - {self.title}"


class SaasPurchaseInvoiceItem(models.Model):
    invoice = models.ForeignKey(SaasPurchaseInvoice, on_delete=models.CASCADE, related_name="items")
    module = models.ForeignKey(ProductModule, on_delete=models.PROTECT, related_name="purchase_invoice_items")
    title = models.CharField(max_length=180)
    unit_price_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    quantity = models.PositiveSmallIntegerField(default=1)
    amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["invoice", "module"], name="saas_invoice_item_unique_module")]
        verbose_name = "ردیف فاکتور SaaS"
        verbose_name_plural = "ردیف‌های فاکتور SaaS"

    def __str__(self):
        return f"{self.invoice_id} - {self.title}"


class PlatformCardTransferSetting(models.Model):
    """Platform-owned destination card for SaaS invoices only."""

    singleton = models.BooleanField(default=True, unique=True, editable=False)
    is_active = models.BooleanField(default=False)
    card_number = models.CharField(max_length=19, blank=True)
    account_holder = models.CharField(max_length=160, blank=True)
    bank_name = models.CharField(max_length=80, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "تنظیم کارت به کارت SaaS"
        verbose_name_plural = "تنظیمات کارت به کارت SaaS"

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(singleton=True)
        return obj

    @property
    def is_configured(self):
        digits = "".join(char for char in self.card_number if char.isdigit())
        return self.is_active and len(digits) == 16 and bool(self.account_holder.strip())


class SaasCardTransferProof(models.Model):
    STATUS_SUBMITTED = "submitted"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"
    STATUS_CHOICES = [
        (STATUS_SUBMITTED, "در انتظار بررسی"),
        (STATUS_APPROVED, "تأیید شده"),
        (STATUS_REJECTED, "رد شده"),
    ]

    invoice = models.OneToOneField(SaasPurchaseInvoice, on_delete=models.CASCADE, related_name="card_transfer_proof")
    amount_toman = models.DecimalField(max_digits=14, decimal_places=2, help_text="مبلغ اعلام‌شده توسط کاربر")
    confirmed_amount_toman = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    destination_card_number = models.CharField(max_length=19)
    destination_account_holder = models.CharField(max_length=160)
    transferred_at = models.DateTimeField()
    reference_code = models.CharField(max_length=100, unique=True)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="submitted_saas_card_transfer_proofs")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_SUBMITTED, db_index=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="reviewed_saas_card_transfer_proofs")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "رسید کارت به کارت SaaS"
        verbose_name_plural = "رسیدهای کارت به کارت SaaS"


class PlatformAuditLog(models.Model):
    ACTION_CHOICES = [
        ("registration_approved", "تأیید ثبت‌نام"),
        ("registration_rejected", "رد ثبت‌نام"),
        ("organization_suspended", "تعلیق سازمان"),
        ("organization_activated", "فعال‌سازی سازمان"),
        ("staff_created", "ایجاد کاربر داخلی"),
        ("staff_status_changed", "تغییر وضعیت کاربر داخلی"),
        ("impersonation_started", "شروع ورود پشتیبانی"),
        ("impersonation_ended", "پایان ورود پشتیبانی"),
        ("password_reset", "بازنشانی رمز عبور"),
        ("password_changed", "تغییر رمز عبور"),
        ("manual_sms_sent", "ارسال پیامک دستی به کاربر"),
        ("module_purchased", "خرید ماژول"),
        ("advertisement_created", "ایجاد تبلیغ"),
        ("advertisement_updated", "ویرایش تبلیغ"),
        ("saas_invoice_created", "ایجاد فاکتور SaaS"),
        ("saas_invoice_manual_approved", "تأیید دستی فاکتور SaaS"),
        ("saas_card_transfer_submitted", "ثبت رسید کارت به کارت SaaS"),
        ("saas_card_transfer_reviewed", "بررسی رسید کارت به کارت SaaS"),
        ("plan_upgraded", "ارتقای پلن"),
        ("platform_settings_updated", "ویرایش تنظیمات پلتفرم"),
        ("theft_sighting_reported", "گزارش مشاهده گوشی سرقتی"),
        ("theft_report_settings_updated", "ویرایش تنظیمات گزارش سرقت"),
        ("theft_reward_approved", "تأیید جایزه گوشی سرقتی"),
        ("theft_reward_paid", "ثبت پرداخت جایزه گوشی سرقتی"),
        ("platform_features_updated", "ویرایش امکانات سراسری"),
        ("platform_news_updated", "مدیریت اخبار پلتفرم"),
    ]

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="platform_audit_actions")
    action = models.CharField(max_length=40, choices=ACTION_CHOICES)
    organization = models.ForeignKey(Organization, on_delete=models.SET_NULL, null=True, blank=True, related_name="audit_logs")
    target_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="platform_audit_targets")
    description = models.TextField(blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "لاگ مدیریت پلتفرم"
        verbose_name_plural = "لاگ‌های مدیریت پلتفرم"

    def __str__(self):
        return f"{self.get_action_display()} - {self.created_at:%Y-%m-%d %H:%M}"


class PlatformBrandingSetting(models.Model):
    logo = models.ImageField(upload_to="platform/branding/logo/", blank=True)
    favicon = models.ImageField(upload_to="platform/branding/favicon/", blank=True)
    default_workshop_logo = models.ImageField(upload_to="platform/branding/workshop-defaults/", blank=True)
    default_workshop_cover = models.ImageField(upload_to="platform/branding/workshop-defaults/", blank=True)
    site_name = models.CharField(max_length=160, default="سامانه مدیریت ایران فیکسیت")
    home_title = models.CharField(max_length=180, default="سامانه مدیریت ایران فیکسیت | مدیریت حرفه‌ای تعمیرات موبایل")
    meta_description = models.CharField(max_length=320, default="سامانه یکپارچه مدیریت تعمیرگاه، پذیرش و رهگیری تعمیرات موبایل ایران فیکسیت")
    meta_keywords = models.CharField(max_length=320, default="تعمیرات موبایل، مدیریت تعمیرگاه، ایران فیکسیت، رهگیری تعمیر")
    google_site_verification = models.CharField(max_length=255, blank=True, help_text="فقط مقدار content کد تأیید Google Search Console")
    contact_address = models.CharField(max_length=320, default="کاشان، خیابان شهید رجایی، روبروی عکاسی بهمن")
    contact_phone = models.CharField(max_length=30, default="09357603886")
    instagram_url = models.URLField(blank=True)
    telegram_url = models.URLField(blank=True)
    whatsapp_url = models.URLField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "هویت بصری پلتفرم"
        verbose_name_plural = "تنظیمات هویت بصری پلتفرم"

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "هویت بصری ایران فیکسیت"


class PlatformHomeHero(models.Model):
    title = models.CharField(max_length=180)
    eyebrow = models.CharField(max_length=100, blank=True)
    description = models.CharField(max_length=420, blank=True)
    image = models.ImageField(upload_to="platform/branding/home-hero/", blank=True)
    image_url = models.CharField(max_length=500, blank=True)
    image_alt = models.CharField(max_length=180, blank=True)
    cta_label = models.CharField(max_length=80, blank=True)
    cta_url = models.CharField(max_length=240, blank=True)
    secondary_label = models.CharField(max_length=80, blank=True)
    secondary_url = models.CharField(max_length=240, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    sort_order = models.PositiveSmallIntegerField(default=0, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "id"]
        verbose_name = "اسلاید هیرو صفحه اصلی"
        verbose_name_plural = "اسلایدهای هیرو صفحه اصلی"

    @property
    def display_image_url(self):
        if self.image:
            return self.image.url
        return self.image_url

    def __str__(self):
        return self.title


class PlatformTrustBadge(models.Model):
    BADGE_TYPES = [
        ("enamad", "اینماد"),
        ("samandehi", "ساماندهی"),
        ("union", "اتحادیه کسب‌وکارهای مجازی"),
        ("ssl", "گواهی امنیت"),
        ("custom", "نماد سفارشی"),
    ]

    badge_type = models.CharField(max_length=20, choices=BADGE_TYPES, default="custom")
    title = models.CharField(max_length=120)
    image = models.ImageField(upload_to="platform/branding/trust/", blank=True)
    image_url = models.URLField(blank=True)
    target_url = models.URLField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "id"]
        verbose_name = "نماد اعتماد صفحه اصلی"
        verbose_name_plural = "نمادهای اعتماد صفحه اصلی"

    @property
    def display_image_url(self):
        if self.image:
            return self.image.url
        return self.image_url

    def __str__(self):
        return self.title



class PlatformTaxSetting(models.Model):
    is_enabled = models.BooleanField(default=True)
    charge_tax_percent = models.DecimalField(max_digits=5, decimal_places=2, default=10)
    title = models.CharField(max_length=120, default="مالیات و عوارض خدمات پلتفرم")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "تنظیم مالیات پلتفرم"
        verbose_name_plural = "تنظیمات مالیات پلتفرم"

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return self.title


class TheftRewardEscrow(models.Model):
    STATUS_CHOICES = [
        ("funded", "وجه نزد پلتفرم"),
        ("claimed", "درخواست یابنده"),
        ("approved", "تأیید پرداخت جایزه"),
        ("paid", "پرداخت‌شده به یابنده"),
        ("refunded", "عودت‌شده به مالک"),
        ("cancelled", "لغوشده"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.SET_NULL, null=True, blank=True, related_name="theft_reward_escrows")
    tenant_schema = models.CharField(max_length=63, blank=True, db_index=True)
    report_id = models.PositiveBigIntegerField(db_index=True)
    report_tracking_code = models.CharField(max_length=24, blank=True, db_index=True)
    imei = models.CharField(max_length=15, db_index=True)
    owner_payment_public_id = models.CharField(max_length=64, blank=True, db_index=True)
    reward_amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="funded", db_index=True)
    finder_sighting_id = models.PositiveBigIntegerField(null=True, blank=True, db_index=True)
    finder_name = models.CharField(max_length=180, blank=True)
    finder_phone = models.CharField(max_length=20, blank=True, db_index=True)
    payout_method = models.CharField(max_length=20, choices=[("card", "کارت بانکی"), ("iban", "شماره شبا")], blank=True)
    payout_account_secret = models.TextField(blank=True)
    payout_account_hint = models.CharField(max_length=80, blank=True)
    claim_note = models.TextField(blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="approved_theft_rewards")
    approved_at = models.DateTimeField(null=True, blank=True)
    payout_reference = models.CharField(max_length=180, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["tenant_schema", "report_id"], name="saas_theft_reward_report_unique")]
        indexes = [models.Index(fields=["status", "created_at"], name="saas_theft_reward_status"), models.Index(fields=["imei", "status"], name="saas_theft_reward_imei")]
        verbose_name = "وجه جایزه گوشی سرقتی"
        verbose_name_plural = "وجوه جایزه گوشی‌های سرقتی"

    def set_payout_account(self, value):
        raw = str(value or "").replace(" ", "").replace("-", "").upper()
        self.payout_account_secret = encrypt_platform_private(raw)
        if raw.startswith("IR") and len(raw) >= 8:
            self.payout_account_hint = f"IR••••••{raw[-6:]}"
        elif len(raw) >= 8:
            self.payout_account_hint = f"{raw[:4]}••••••••{raw[-4:]}"
        else:
            self.payout_account_hint = "ثبت شده" if raw else ""

    def get_payout_account(self):
        return decrypt_platform_private(self.payout_account_secret)

    def __str__(self):
        return f"{self.imei} - {self.reward_amount_toman} - {self.status}"


class TheftReportSetting(models.Model):
    is_enabled = models.BooleanField(default=True)
    payment_required = models.BooleanField(default=True)
    price_toman = models.DecimalField(max_digits=14, decimal_places=2, default=36500)
    service_title = models.CharField(max_length=160, default="ثبت گزارش سرقت IMEI")
    approval_mode = models.CharField(max_length=20, choices=[("automatic", "تأیید خودکار پس از پرداخت"), ("manual", "تأیید دستی سوپرادمین")], default="manual", db_index=True)
    public_cta_enabled = models.BooleanField(default=True)
    base_validity_days = models.PositiveSmallIntegerField(default=30)
    renewal_months = models.PositiveSmallIntegerField(default=6)
    renewal_price_toman = models.DecimalField(max_digits=14, decimal_places=2, default=150000)
    renewal_reminder_days_before = models.PositiveSmallIntegerField(default=7)
    renewal_sms_enabled = models.BooleanField(default=True)
    terms_version = models.CharField(max_length=30, default="1.0")
    terms_text = models.TextField(default=(
        "ثبت‌کننده صحت اطلاعات، مالکیت یا اختیار قانونی خود را تأیید می‌کند. این خدمت فقط یک هشدار اطلاعاتی "
        "برای شبکه کاربران ایران فیکسیت است و جایگزین اعلام رسمی به پلیس یا مراجع قضایی نیست. ایران فیکسیت "
        "یافتن یا بازگرداندن دستگاه را تضمین نمی‌کند. هزینه پرداختی بابت ثبت، پردازش و انتشار هشدار است. "
        "اطلاعات هویتی، IMEI و موقعیت تقریبی فقط برای اجرای این خدمت، پیگیری قانونی و جلوگیری از سوءاستفاده "
        "پردازش می‌شود. گزارش خلاف واقع می‌تواند غیرفعال و برای رسیدگی قانونی ارائه شود. مالک موظف است پس از "
        "پیداشدن دستگاه، درخواست بستن گزارش را اعلام کند. تأیید شماره موبایل و پذیرش این متن به‌عنوان ثبت رضایت "
        "الکترونیکی همراه با زمان و نسخه قوانین نگهداری می‌شود."
    ))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "تنظیم گزارش سرقت"
        verbose_name_plural = "تنظیمات گزارش سرقت"

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def is_ready_for_public_submission(self):
        return bool(self.is_enabled and (not self.payment_required or self.price_toman > 0))

    def __str__(self):
        return "تنظیمات گزارش سرقت"


class PlatformHelpSetting(models.Model):
    financial_intro_title = models.CharField(max_length=180, default="راه‌اندازی سیستم مالی تعمیرگاه")
    financial_intro_body = models.TextField(default="ابتدا سال مالی، حساب‌های بانکی، کارت‌خوان‌ها، دسته هزینه‌ها و طرف‌حساب‌ها را تکمیل کنید. سپس دریافت، پرداخت، خرید، فروش و چک‌ها را فقط از مسیر اسناد مالی ثبت کنید تا سود و مانده‌ها قابل اتکا باشند.")
    financial_setup_steps = models.JSONField(default=list, blank=True)
    direct_cost_help = models.TextField(default="هزینه مستقیم شامل خرید قطعه مصرف‌شده، اجرت تعمیرکار و هزینه مستقیم همان پرونده است. هزینه‌های عمومی مانند اجاره و حقوق ثابت در هزینه عملیاتی ثبت می‌شوند.")
    net_profit_help = models.TextField(default="سود خالص = درآمد پس از تخفیف − هزینه مستقیم − هزینه عملیاتی − حقوق ثابت و سربار ثبت‌شده در دوره.")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "تنظیم راهنمای سامانه"
        verbose_name_plural = "تنظیمات راهنمای سامانه"

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        if not obj.financial_setup_steps:
            obj.financial_setup_steps = ["تعریف سال مالی باز", "ثبت حساب بانکی و کارت‌خوان", "تعریف دسته‌های هزینه", "ثبت طرف‌حساب‌ها و مانده افتتاحیه", "کنترل روش‌های پرداخت و لینک پرداخت شخصی"]
            obj.save(update_fields=["financial_setup_steps", "updated_at"])
        return obj



class PlatformAISetting(models.Model):
    CONNECTION_STATUS = [
        ("unknown", "بررسی نشده"),
        ("connected", "متصل است"),
        ("failed", "اتصال ناموفق"),
    ]

    provider = models.CharField(max_length=30, default="openai")
    model = models.CharField(max_length=80, default="gpt-4.1-mini")
    api_key = models.CharField(max_length=260, blank=True)
    system_prompt = models.TextField(default="شما دستیار فنی تعمیرات موبایل هستید. پاسخ را فارسی، مرحله‌ای، ایمن و قابل اجرا بنویسید. از توصیه‌های خطرناک بدون هشدار ایمنی خودداری کنید.")
    is_enabled = models.BooleanField(default=False)
    timeout_seconds = models.PositiveIntegerField(default=30)
    max_output_tokens = models.PositiveIntegerField(default=900)
    last_connection_status = models.CharField(max_length=20, choices=CONNECTION_STATUS, default="unknown")
    last_connection_checked_at = models.DateTimeField(null=True, blank=True)
    last_connection_error = models.CharField(max_length=500, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "تنظیم هوش مصنوعی"
        verbose_name_plural = "تنظیمات هوش مصنوعی"

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return f"{self.provider} / {self.model}"


class PlatformImeiProviderSetting(models.Model):
    CONNECTION_STATUS = [
        ("unknown", "بررسی نشده"),
        ("connected", "متصل است"),
        ("failed", "اتصال ناموفق"),
    ]

    provider = models.CharField(max_length=30, default="alpha_imeicheck")
    api_key = models.CharField(max_length=260, blank=True)
    endpoint_url = models.CharField(
        max_length=500,
        default="https://alpha.imeicheck.com/api/free_with_key/modelBrandName?key={token}&imei={imei}&format=json",
    )
    is_enabled = models.BooleanField(default=False)
    timeout_seconds = models.PositiveSmallIntegerField(default=6)
    last_connection_status = models.CharField(max_length=20, choices=CONNECTION_STATUS, default="unknown")
    last_connection_checked_at = models.DateTimeField(null=True, blank=True)
    last_connection_error = models.CharField(max_length=500, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "تنظیم سرویس IMEI"
        verbose_name_plural = "تنظیمات سرویس IMEI"

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "Alpha IMEICheck API"


class PlatformFeatureSetting(models.Model):
    part_chat_enabled = models.BooleanField(default=True)
    part_market_fee_enabled = models.BooleanField(default=False)
    part_market_fee_toman = models.DecimalField(max_digits=14, decimal_places=0, default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "امکانات سراسری پلتفرم"
        verbose_name_plural = "تنظیمات امکانات سراسری پلتفرم"

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "امکانات سراسری پلتفرم"


class PartMarketFeeDebit(models.Model):
    """Immutable audit row for the one-time platform fee charged on quote acceptance."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="part_market_fee_debits")
    source_schema_name = models.CharField(max_length=63, db_index=True)
    part_request_id = models.PositiveBigIntegerField()
    part_offer_id = models.PositiveBigIntegerField()
    idempotency_key = models.CharField(max_length=140, unique=True)
    amount_toman = models.DecimalField(max_digits=14, decimal_places=0)
    balance_before_toman = models.DecimalField(max_digits=14, decimal_places=2)
    balance_after_toman = models.DecimalField(max_digits=14, decimal_places=2)
    charged_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="part_market_fee_debits")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["source_schema_name", "part_request_id"], name="saas_part_market_req_fee_once"),
        ]
        indexes = [models.Index(fields=["organization", "-created_at"], name="saas_pm_fee_org_date_idx")]

    def __str__(self):
        return f"{self.organization_id} - {self.amount_toman} Toman"


class PlatformDashboardSnapshot(models.Model):
    """Durable fallback for expensive cross-tenant dashboard aggregates."""

    key = models.CharField(max_length=64, unique=True)
    payload = models.JSONField(default=dict, encoder=DjangoJSONEncoder)
    generated_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["key"]

    def __str__(self):
        return self.key


class PlatformSiteStatusSetting(models.Model):
    MODE_NORMAL = "normal"
    MODE_NOTICE = "notice"
    MODE_MAINTENANCE = "maintenance"
    MODE_CHOICES = [
        (MODE_NORMAL, "سایت فعال"),
        (MODE_NOTICE, "نمایش پیام مهم"),
        (MODE_MAINTENANCE, "در دست ساخت / توقف دسترسی عمومی"),
    ]

    mode = models.CharField(max_length=20, choices=MODE_CHOICES, default=MODE_NORMAL, db_index=True)
    title = models.CharField(max_length=180, default="در حال بهبود ایران فیکسیت هستیم")
    message = models.TextField(
        max_length=2000,
        default="برای ارائه تجربه بهتر، بخشی از سامانه در حال به‌روزرسانی است. خیلی زود برمی‌گردیم.",
    )
    action_label = models.CharField(max_length=80, blank=True)
    action_url = models.CharField(max_length=500, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="platform_site_status_updates",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "وضعیت دسترسی سایت"
        verbose_name_plural = "تنظیمات وضعیت دسترسی سایت"

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return self.get_mode_display()


class PlatformNewsItem(models.Model):
    SOURCE_CHOICES = [
        ("manual", "ثبت دستی"),
        ("ai", "جست‌وجو و نگارش هوش مصنوعی"),
    ]

    title = models.CharField(max_length=180)
    summary = models.TextField(max_length=900)
    source_type = models.CharField(max_length=20, choices=SOURCE_CHOICES, default="manual", db_index=True)
    source_name = models.CharField(max_length=120, blank=True)
    source_url = models.URLField(blank=True)
    ai_prompt = models.TextField(blank=True)
    is_active = models.BooleanField(default=False, db_index=True)
    is_pinned = models.BooleanField(default=False, db_index=True)
    published_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="platform_news_items",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_pinned", "-published_at", "-id"]
        verbose_name = "خبر داشبورد"
        verbose_name_plural = "اخبار داشبورد"

    def __str__(self):
        return self.title


class PlatformAnnouncement(models.Model):
    AUDIENCE_CHOICES = [
        ("all", "همه پنل‌ها"), ("superadmin", "سوپرادمین"),
        ("workshop_owner", "مدیران تعمیرگاه"), ("technician", "تعمیرکاران"),
        ("staff", "کارکنان تعمیرگاه"), ("supplier", "تأمین‌کنندگان"),
        ("courier", "پیک‌ها"), ("warranty_company", "شرکت‌های گارانتی"),
        ("individual", "کاربران شخصی"),
    ]
    title = models.CharField(max_length=180)
    body = models.TextField(max_length=3000)
    image = models.ImageField(upload_to="platform/announcements/%Y/%m/", blank=True)
    audience = models.CharField(max_length=30, choices=AUDIENCE_CHOICES, default="all", db_index=True)
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True, related_name="platform_announcements")
    starts_at = models.DateTimeField(default=timezone.now, db_index=True)
    ends_at = models.DateTimeField(null=True, blank=True, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    priority = models.PositiveSmallIntegerField(default=0)
    action_label = models.CharField(max_length=80, blank=True)
    action_url = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_platform_announcements")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-priority", "-starts_at", "-id"]
        verbose_name = "اطلاع‌رسانی عمومی"
        verbose_name_plural = "اطلاع‌رسانی‌های عمومی"

    def __str__(self):
        return self.title


class PlatformAnnouncementDismissal(models.Model):
    announcement = models.ForeignKey(PlatformAnnouncement, on_delete=models.CASCADE, related_name="dismissals")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="dismissed_platform_announcements")
    dismissed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["announcement", "user"], name="saas_unique_announcement_dismissal")]
        verbose_name = "مشاهده اطلاع‌رسانی"
        verbose_name_plural = "مشاهده‌های اطلاع‌رسانی"


class SupportTicket(models.Model):
    STATUS_OPEN = "open"
    STATUS_PENDING_ADMIN = "pending_admin"
    STATUS_PENDING_USER = "pending_user"
    STATUS_RESOLVED = "resolved"
    STATUS_CLOSED = "closed"
    STATUS_CHOICES = [
        (STATUS_OPEN, "باز"),
        (STATUS_PENDING_ADMIN, "در انتظار پاسخ سوپرادمین"),
        (STATUS_PENDING_USER, "در انتظار پاسخ کاربر"),
        (STATUS_RESOLVED, "حل‌شده"),
        (STATUS_CLOSED, "بسته‌شده"),
    ]

    PRIORITY_CHOICES = [
        ("low", "کم"),
        ("normal", "عادی"),
        ("high", "مهم"),
        ("urgent", "فوری"),
    ]

    CATEGORY_CHOICES = [
        ("support", "پشتیبانی عمومی"),
        ("billing", "مالی و فاکتور"),
        ("technical", "خطای فنی"),
        ("access", "دسترسی و نقش‌ها"),
        ("parts", "قطعات آنلاین"),
        ("warranty", "گارانتی"),
        ("ai", "هوش مصنوعی"),
        ("feature", "درخواست امکان جدید"),
        ("other", "سایر"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    organization = models.ForeignKey(Organization, on_delete=models.SET_NULL, null=True, blank=True, related_name="support_tickets")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="support_tickets")
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="assigned_support_tickets")
    title = models.CharField(max_length=180)
    category = models.CharField(max_length=30, choices=CATEGORY_CHOICES, default="support", db_index=True)
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default="normal", db_index=True)
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default=STATUS_OPEN, db_index=True)
    last_message_at = models.DateTimeField(default=timezone.now, db_index=True)
    last_user_seen_at = models.DateTimeField(null=True, blank=True)
    last_admin_seen_at = models.DateTimeField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_message_at", "-id"]
        indexes = [
            models.Index(fields=["status", "last_message_at"]),
            models.Index(fields=["organization", "status"]),
        ]
        verbose_name = "تیکت پشتیبانی"
        verbose_name_plural = "تیکت‌های پشتیبانی"

    @property
    def is_closed(self):
        return self.status in {self.STATUS_RESOLVED, self.STATUS_CLOSED}

    @property
    def needs_admin_attention(self):
        return self.status in {self.STATUS_OPEN, self.STATUS_PENDING_ADMIN}

    def touch_from_message(self, *, sender_is_admin: bool):
        self.last_message_at = timezone.now()
        self.status = self.STATUS_PENDING_USER if sender_is_admin else self.STATUS_PENDING_ADMIN
        if sender_is_admin:
            self.last_admin_seen_at = self.last_message_at
        else:
            self.last_user_seen_at = self.last_message_at
        self.save(update_fields=["status", "last_message_at", "last_user_seen_at", "last_admin_seen_at", "updated_at"])

    def __str__(self):
        return f"#{self.id} {self.title}"


class SupportTicketMessage(models.Model):
    ticket = models.ForeignKey(SupportTicket, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="support_ticket_messages")
    sender_is_admin = models.BooleanField(default=False, db_index=True)
    body = models.TextField()
    attachment = models.FileField(upload_to="support-tickets/", blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=260, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["created_at", "id"]
        verbose_name = "پیام تیکت"
        verbose_name_plural = "پیام‌های تیکت"

    def __str__(self):
        return f"{self.ticket_id} / {self.created_at:%Y-%m-%d %H:%M}"


class PaymentCallbackRoute(models.Model):
    """Public-schema route from a gateway callback UUID to its tenant schema."""

    transaction_public_id = models.UUIDField(unique=True, db_index=True)
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="payment_callback_routes"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "مسیر بازگشت پرداخت"
        verbose_name_plural = "مسیرهای بازگشت پرداخت"

    def __str__(self):
        return f"{self.transaction_public_id} -> {self.organization_id}"


class PersonalPaymentLink(models.Model):
    """Public, unguessable payment page owned by one organization.

    The route lives in the shared schema so the public URL can resolve the
    target tenant before entering its schema. Gateway secrets are never stored
    here; only the configured gateway code is retained.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    organization = models.OneToOneField(
        Organization, on_delete=models.CASCADE, related_name="personal_payment_link"
    )
    title = models.CharField(max_length=160, default="پرداخت آنلاین حساب")
    gateway_code = models.CharField(max_length=20, blank=True)
    minimum_amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=10000)
    maximum_amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=500000000)
    is_active = models.BooleanField(default=False, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_personal_payment_links"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["organization_id"]
        verbose_name = "لینک پرداخت شخصی"
        verbose_name_plural = "لینک‌های پرداخت شخصی"

    def clean(self):
        super().clean()
        if self.minimum_amount_toman < 1000:
            raise ValidationError({"minimum_amount_toman": "حداقل مبلغ نمی‌تواند کمتر از ۱٬۰۰۰ تومان باشد."})
        if self.maximum_amount_toman < self.minimum_amount_toman:
            raise ValidationError({"maximum_amount_toman": "حداکثر مبلغ باید از حداقل مبلغ بیشتر باشد."})

    def __str__(self):
        return f"{self.organization} - {self.title}"


class AuctionValuationAssignment(models.Model):
    STATUS_CHOICES = [
        ("pending", "در انتظار قیمت‌گذاری"),
        ("responded", "قیمت‌گذاری شد"),
        ("expired", "منقضی شد"),
        ("cancelled", "لغو شد"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    auction_public_id = models.UUIDField(db_index=True)
    auction_schema_name = models.CharField(max_length=63, db_index=True)
    assigned_organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="auction_valuation_assignments"
    )
    city_match = models.BooleanField(default=False)
    device_snapshot = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    quoted_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    condition_note = models.TextField(blank=True)
    quality_score = models.PositiveSmallIntegerField(null=True, blank=True)
    score_note = models.CharField(max_length=500, blank=True)
    scored_by_label = models.CharField(max_length=180, blank=True)
    scored_at = models.DateTimeField(null=True, blank=True)
    responded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="auction_valuation_responses"
    )
    responded_at = models.DateTimeField(null=True, blank=True)
    viewed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    admin_note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["auction_schema_name", "auction_public_id", "assigned_organization"],
                name="unique_auction_valuation_assignment",
            ),
            models.CheckConstraint(
                condition=models.Q(quality_score__isnull=True) | models.Q(quality_score__gte=1, quality_score__lte=5),
                name="auction_valuation_quality_score_1_5",
            ),
        ]
        indexes = [models.Index(fields=["assigned_organization", "status", "-created_at"], name="saas_aucti_assigne_7d7d62_idx")]
        verbose_name = "ارجاع کارشناسی مزایده"
        verbose_name_plural = "ارجاع‌های کارشناسی مزایده"

    def __str__(self):
        return f"{self.auction_public_id} → {self.assigned_organization}"


class TenantOwnedModel(models.Model):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="%(app_label)s_%(class)s_records",
        db_index=True,
    )

    objects = TenantManager()
    all_objects = models.Manager()

    class Meta:
        abstract = True


class WebPushSubscription(models.Model):
    """Browser push endpoint owned by one authenticated user.

    The model lives in the shared schema because Django users and role memberships
    are shared. ``organization`` records which tenant/panel was active when the
    subscription was created, while user-level notifications still work across
    role subdomains.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="web_push_subscriptions",
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="web_push_subscriptions",
    )
    endpoint = models.URLField(max_length=1000, unique=True)
    p256dh = models.CharField(max_length=300)
    auth = models.CharField(max_length=180)
    user_agent = models.CharField(max_length=500, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    failure_count = models.PositiveSmallIntegerField(default=0)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_failure_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["user", "is_active"], name="saas_push_user_active"),
            models.Index(fields=["organization", "is_active"], name="saas_push_org_active"),
        ]
        verbose_name = "اشتراک اعلان مرورگر"
        verbose_name_plural = "اشتراک‌های اعلان مرورگر"

    def __str__(self):
        return f"{self.user_id} - {self.endpoint[:60]}"


class PlatformRepairImeiHistory(models.Model):
    """Minimal cross-tenant, pseudonymous repair history for workshop intake lookup."""

    imei_hash = models.CharField(max_length=64, db_index=True)
    repair_key = models.CharField(max_length=64, unique=True)
    device_label = models.CharField(max_length=180, blank=True)
    issue_label = models.CharField(max_length=320, blank=True)
    status_label = models.CharField(max_length=40, blank=True)
    result_label = models.CharField(max_length=40, blank=True)
    occurred_at = models.DateTimeField(db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-occurred_at",)
        indexes = [models.Index(fields=("imei_hash", "-occurred_at"), name="saas_imei_hist_recent_idx")]
        verbose_name = "سابقهٔ فنی ناشناس IMEI"
        verbose_name_plural = "سوابق فنی ناشناس IMEI"


class MobileApiSession(models.Model):
    """Revocable per-device credentials for native API clients.

    Raw credentials are returned once to the client; only keyed hashes are
    persisted so a database-only disclosure does not reveal usable tokens.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mobile_api_sessions",
    )
    device_id = models.CharField(max_length=100, db_index=True)
    device_name = models.CharField(max_length=120, blank=True)
    password_fingerprint = models.CharField(max_length=64)
    access_token_hash = models.CharField(max_length=64, unique=True)
    refresh_token_hash = models.CharField(max_length=64, unique=True)
    previous_refresh_token_hash = models.CharField(max_length=64, unique=True, null=True, blank=True)
    access_expires_at = models.DateTimeField(db_index=True)
    refresh_expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True, db_index=True)
    revoked_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "revoked_at"], name="saas_mobile_user_rev_idx")]
        verbose_name = "نشست اپلیکیشن موبایل"
        verbose_name_plural = "نشست‌های اپلیکیشن موبایل"

    def __str__(self):
        return f"{self.user_id} - {self.device_name or self.device_id}"


class AuctionSellerMonthlyQuota(models.Model):
    """PII-minimal global reservation: one auction listing per identity/month."""

    identity_hash = models.CharField(max_length=64)
    jalali_year = models.PositiveSmallIntegerField()
    jalali_month = models.PositiveSmallIntegerField()
    auction_schema_name = models.CharField(max_length=63)
    auction_public_id = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["identity_hash", "jalali_year", "jalali_month"],
                name="saas_auction_seller_month_uniq",
            ),
        ]
        verbose_name = "سهمیه ماهانه آگهی مزایده"
        verbose_name_plural = "سهمیه‌های ماهانه آگهی مزایده"
