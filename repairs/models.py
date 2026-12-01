import base64
import hashlib
import json
import secrets
import uuid
from datetime import timedelta

from django.db import connection, models
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.core import signing
from cryptography.fernet import Fernet, InvalidToken
from django.utils import timezone
from django.conf import settings
from devices.models import Device
from technicians.models import Technician
from saas.models import TenantOwnedModel
from saas.context import get_current_organization_id

NUMERIC_ONLY_VALIDATOR = RegexValidator(r"^\d+$", "این فیلد فقط باید شامل عدد باشد.")
NATIONAL_CODE_VALIDATOR = RegexValidator(r"^\d{10}$", "کد ملی باید دقیقاً ۱۰ رقم عددی باشد.")
LICENSE_NUMBER_VALIDATOR = RegexValidator(r"^\d{10}$", "شماره جواز باید دقیقاً ۱۰ رقم عددی باشد.")

DEVICE_PASSWORD_PREFIX = "fernet:v1:"


THEFT_PAYMENT_PAYLOAD_PREFIX = "fernet:theft:v1:"


def _theft_payment_cipher():
    material = f"iranfixit-theft-payment-v1:{settings.SECRET_KEY}".encode("utf-8")
    key = base64.urlsafe_b64encode(hashlib.sha256(material).digest())
    return Fernet(key)


def encrypt_theft_payment_payload(payload):
    raw = json.dumps(payload or {}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    token = _theft_payment_cipher().encrypt(raw).decode("ascii")
    return f"{THEFT_PAYMENT_PAYLOAD_PREFIX}{token}"


def decrypt_theft_payment_payload(value):
    if not value or not value.startswith(THEFT_PAYMENT_PAYLOAD_PREFIX):
        return {}
    try:
        token = value[len(THEFT_PAYMENT_PAYLOAD_PREFIX):].encode("ascii")
        return json.loads(_theft_payment_cipher().decrypt(token).decode("utf-8"))
    except (InvalidToken, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def generate_theft_payment_order_id():
    # All supported PSP adapters accept a decimal order identifier. Keeping it
    # below signed BIGINT also avoids failures in Sadad/Mellat integrations.
    date_part = timezone.now().strftime("%y%m%d")
    random_part = "".join(secrets.choice("0123456789") for _ in range(12))
    return f"{date_part}{random_part}"


def generate_online_tracking_code():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "EST-" + "".join(secrets.choice(alphabet) for _ in range(12))


def _device_password_cipher():
    material = f"iranfixit-device-password-v1:{settings.SECRET_KEY}".encode("utf-8")
    key = base64.urlsafe_b64encode(hashlib.sha256(material).digest())
    return Fernet(key)


def encrypt_device_password(value: str) -> str:
    token = _device_password_cipher().encrypt((value or "").encode("utf-8")).decode("ascii")
    return f"{DEVICE_PASSWORD_PREFIX}{token}"


def decrypt_device_password(value: str) -> str:
    if not value or not value.startswith(DEVICE_PASSWORD_PREFIX):
        return ""
    token = value[len(DEVICE_PASSWORD_PREFIX):].encode("ascii")
    try:
        return _device_password_cipher().decrypt(token).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeDecodeError):
        return ""


class Repair(TenantOwnedModel):
    STATUS = [
        ("received", "پذیرش اولیه"),
        ("waiting_coordination", "منتظر هماهنگی"),
        ("waiting_part", "منتظر قطعه"),
        ("checking", "در حال بررسی"),
        ("repairing", "در حال تعمیر"),
        ("outsourced", "واسپاری"),
        ("done", "آماده تحویل"),
        ("returned", "مرجوعی"),
        ("delivered", "تحویل شده"),
    ]
    RESULT = [
        ("pending", "در جریان"),
        ("success", "موفق"),
        ("failed", "ناموفق"),
        ("no_action", "بدون اقدام"),
    ]

    device = models.ForeignKey(Device, on_delete=models.CASCADE)
    code = models.CharField(max_length=10, unique=True, null=True, blank=True)
    problem = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS, default="received")
    repair_result = models.CharField(max_length=20, choices=RESULT, default="pending")
    result_note = models.TextField(blank=True)
    device_password_type = models.CharField(max_length=30, blank=True)
    device_password_secret = models.TextField(blank=True)
    device_password_updated_at = models.DateTimeField(null=True, blank=True)
    theft_alert_report = models.ForeignKey(
        "devices.ImeiReport",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="acknowledged_repairs",
    )
    theft_alert_acknowledged = models.BooleanField(default=False)
    theft_alert_acknowledged_at = models.DateTimeField(null=True, blank=True)
    estimated_customer_cost = models.DecimalField(max_digits=14, decimal_places=2, default=0, help_text="برآورد اطلاع‌رسانی به مشتری؛ بدون اثر حسابداری")
    estimated_workshop_cost = models.DecimalField(max_digits=14, decimal_places=2, default=0, help_text="برآورد داخلی تعمیرگاه؛ بدون اثر حسابداری")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    delivery_recipient_type = models.CharField(
        max_length=20,
        choices=[("owner", "مالک دستگاه"), ("proxy", "مراجعه‌کننده معرفی‌شده")],
        default="owner",
    )
    delivery_recipient_first_name = models.CharField(max_length=80, blank=True)
    delivery_recipient_last_name = models.CharField(max_length=100, blank=True)
    delivery_owner_otp_verified_at = models.DateTimeField(null=True, blank=True)
    delivery_verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="verified_repair_deliveries",
    )

    class Meta:
        indexes = [
            models.Index(fields=["organization", "status", "updated_at"], name="repair_org_status_idx"),
            models.Index(fields=["organization", "repair_result"], name="repair_org_result_idx"),
            models.Index(fields=["device", "created_at"], name="repair_device_date_idx"),
        ]

    def set_device_password(self, raw_password, password_type=""):
        raw_password = (raw_password or "").strip()
        self.device_password_type = (password_type or "").strip()
        if raw_password:
            self.device_password_secret = encrypt_device_password(raw_password)
            self.device_password_updated_at = timezone.now()
        else:
            self.device_password_secret = ""
            self.device_password_updated_at = None

    def get_device_password(self):
        if not self.device_password_secret:
            return ""
        if self.device_password_secret.startswith(DEVICE_PASSWORD_PREFIX):
            return decrypt_device_password(self.device_password_secret)
        # Compatibility for values created before 20.11.0. They are upgraded
        # by migration 0061, but the fallback avoids locking an old record.
        try:
            data = signing.loads(self.device_password_secret, salt="repair-device-password")
            return data.get("value", "")
        except signing.BadSignature:
            return ""

    @property
    def has_device_password(self):
        return bool(self.device_password_secret)

    @classmethod
    def make_code(cls):
        while True:
            code = "".join(str(secrets.randbelow(10)) for _ in range(10))
            if not cls.objects.filter(code=code).exists():
                return code

    def save(self, *args, **kwargs):
        if not self.organization_id and self.device_id:
            self.organization_id = getattr(self.device, "organization_id", None)
        if not self.code:
            self.code = self.make_code()
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            kwargs["update_fields"] = set(update_fields) | {"updated_at"}
        super().save(*args, **kwargs)


class RepairAccessory(TenantOwnedModel):
    """A separately auditable accessory received with a repair."""

    repair = models.ForeignKey(Repair, on_delete=models.CASCADE, related_name="received_accessories")
    title = models.CharField(max_length=200)
    source_system = models.CharField(max_length=60, blank=True, db_index=True)
    legacy_key = models.CharField(max_length=160, blank=True)
    needs_review = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["repair_id", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "source_system", "legacy_key"],
                condition=models.Q(legacy_key__gt=""),
                name="repair_accessory_legacy_key_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "repair", "id"], name="repair_accessory_repair_idx"),
        ]

    def save(self, *args, **kwargs):
        if not self.organization_id and self.repair_id:
            self.organization_id = getattr(self.repair, "organization_id", None)
        self.title = " ".join(str(self.title or "").split())[:200]
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class RepairAttachment(TenantOwnedModel):
    KIND = [
        ("intake", "مستند وضعیت هنگام پذیرش"),
        ("diagnosis", "مستند عیب‌یابی"),
        ("delivery", "مستند تحویل"),
        ("other", "سایر"),
    ]

    repair = models.ForeignKey(Repair, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to="repairs/attachments/%Y/%m/")
    kind = models.CharField(max_length=20, choices=KIND, default="intake")
    title = models.CharField(max_length=160, blank=True)
    note = models.CharField(max_length=240, blank=True)
    is_approved = models.BooleanField(default=False)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="approved_repair_attachments")
    approved_at = models.DateTimeField(null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at"]
        verbose_name = "فایل پیوست تعمیر"
        verbose_name_plural = "فایل‌های پیوست تعمیر"

    def __str__(self):
        return self.title or f"پیوست تعمیر {self.repair.code or self.repair_id}"


class RepairFeedback(TenantOwnedModel):
    repair = models.OneToOneField(Repair, on_delete=models.CASCADE, related_name="feedback")
    customer_score = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(5)],
    )
    customer_comment = models.TextField(blank=True)
    customer_submitted_at = models.DateTimeField(null=True, blank=True)
    workshop_customer_score = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(5)],
    )
    workshop_customer_note = models.TextField(blank=True)
    workshop_submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submitted_repair_customer_feedbacks",
    )
    workshop_submitted_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        verbose_name = "بازخورد پذیرش"
        verbose_name_plural = "بازخوردهای پذیرش"

    def __str__(self):
        return f"Feedback for {self.repair.code or self.repair_id}"


class RepairIssueCost(TenantOwnedModel):
    PART_QUALITY = [
        ("original", "اصلی"),
        ("high_copy", "های کپی"),
        ("copy", "کپی"),
        ("used", "استوک"),
        ("none", "بدون قطعه"),
    ]
    PAYMENT_METHOD = [
        ("cash", "نقدی"),
        ("credit", "نسیه"),
        ("card", "کارت"),
        ("transfer", "کارت به کارت"),
        ("none", "ثبت نشده"),
    ]

    repair = models.ForeignKey(Repair, on_delete=models.CASCADE, related_name="issue_costs")
    title = models.CharField(max_length=200)
    # Public-catalog reference by value, deliberately not a cross-schema FK.
    canonical_issue_uuid = models.UUIDField(null=True, blank=True, db_index=True)
    canonical_issue_key = models.CharField(max_length=240, blank=True, db_index=True)
    part_name = models.CharField(max_length=200, blank=True)
    inventory_part = models.ForeignKey("InventoryPart", on_delete=models.SET_NULL, null=True, blank=True, related_name="repair_issue_costs")
    inventory_quantity = models.DecimalField(max_digits=12, decimal_places=2, default=1)
    part_color = models.CharField(max_length=80, blank=True)
    part_quality = models.CharField(max_length=20, choices=PART_QUALITY, default="none")
    part_buy_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    part_profit = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    seller = models.CharField(max_length=200, blank=True)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHOD, default="none")
    technician = models.ForeignKey(Technician, on_delete=models.SET_NULL, null=True, blank=True)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_repair_issue_costs",
        help_text="مدیر یا کاربری که این پذیرش/آیتم را به تعمیرکار ارجاع داده است.",
    )
    technician_fee = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shop_profit = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    extra_cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    gross_price_snapshot = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    net_price_snapshot = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    price_snapshot_at = models.DateTimeField(null=True, blank=True)
    currency_unit = models.CharField(max_length=12, default="toman")
    analytics_synced_at = models.DateTimeField(null=True, blank=True)
    note = models.TextField(blank=True)
    is_done = models.BooleanField(default=False)
    technician_proposed_status = models.CharField(max_length=30, blank=True, db_index=True)
    technician_proposed_note = models.CharField(max_length=500, blank=True)
    technician_proposed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]
        indexes = [
            models.Index(fields=["technician", "updated_at", "id"], name="issue_tech_updated_idx"),
            models.Index(fields=["organization", "updated_at", "id"], name="issue_org_updated_idx"),
        ]

    @property
    def part_price(self):
        return self.part_buy_price + self.part_profit

    @property
    def repair_cost(self):
        return self.part_price + self.technician_fee + self.shop_profit + self.extra_cost

    def __str__(self):
        return f"{self.repair.code or self.repair_id} - {self.title}"


class PartSeller(models.Model):
    organization = models.ForeignKey(
        "saas.Organization",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="part_sellers",
    )
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="part_seller_profile",
    )
    name = models.CharField(max_length=200)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    province = models.CharField(max_length=120, blank=True)
    city = models.CharField(max_length=120, blank=True)
    country = models.CharField(max_length=80, default="ایران", blank=True)
    address = models.TextField(blank=True)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    note = models.TextField(blank=True)
    store_description = models.TextField(blank=True)
    working_hours = models.CharField(max_length=220, blank=True)
    default_warranty_days = models.PositiveIntegerField(default=0)
    warranty_terms = models.TextField(blank=True)
    is_open_for_visits = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    completed_sales_count = models.PositiveIntegerField(default=0)
    trust_score = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "name"],
                name="repairs_partseller_org_name_unique",
            ),
        ]
        verbose_name = "فروشنده قطعه"
        verbose_name_plural = "فروشندگان قطعه"

    def __str__(self):
        return self.name


class PartRequest(TenantOwnedModel):
    STATUS = [
        ("open", "در انتظار پیشنهاد"),
        ("quoted", "پیشنهاد دریافت شده"),
        ("accepted", "پیشنهاد انتخاب شده"),
        ("waiting_dispatch", "در انتظار ارسال"),
        ("dispatched", "ارسال شد"),
        ("delivered", "تحویل تعمیرگاه"),
        ("returned", "مرجوعی قطعه"),
        ("fulfilled", "قطعه تامین شده"),
        ("cancelled", "لغو شده"),
    ]
    URGENCY = [
        ("normal", "عادی"),
        ("urgent", "فوری"),
        ("critical", "خیلی فوری"),
    ]
    QUALITY = [
        ("original", "اصلی"),
        ("high_copy", "های‌کپی"),
        ("copy", "کپی"),
        ("used", "استوک"),
        ("any", "فرقی ندارد"),
    ]

    repair = models.ForeignKey(Repair, on_delete=models.CASCADE, related_name="part_requests")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_part_requests",
    )
    master_item = models.ForeignKey(
        "saas.PlatformCatalogItem",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="part_requests",
        limit_choices_to={"item_type": "part_item"},
    )
    part_name = models.CharField(max_length=220)
    part_category = models.CharField(max_length=160, blank=True)
    quantity = models.PositiveIntegerField(default=1)
    device_brand = models.CharField(max_length=100, blank=True)
    device_model = models.CharField(max_length=160, blank=True)
    color = models.CharField(max_length=80, blank=True)
    quality = models.CharField(max_length=20, choices=QUALITY, default="any")
    urgency = models.CharField(max_length=20, choices=URGENCY, default="normal")
    max_budget = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    note = models.TextField(blank=True)
    batch_code = models.CharField(max_length=24, blank=True, db_index=True)
    batch_title = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default="open", db_index=True)
    selected_offer = models.ForeignKey(
        "PartOffer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="selected_for_requests",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "درخواست قطعه"
        verbose_name_plural = "درخواست‌های قطعه"

    @property
    def is_open_for_offers(self):
        return self.status in {"open", "quoted"}

    def __str__(self):
        return f"{self.repair.code} - {self.part_name}"


class PartOffer(TenantOwnedModel):
    # The offer belongs to the requesting workshop while its seller belongs to
    # a supplier organization. This is an intentional marketplace boundary.
    cross_tenant_relation_fields = {"seller"}

    STATUS = [
        ("pending", "در انتظار بررسی"),
        ("accepted", "پذیرفته شده"),
        ("waiting_dispatch", "در انتظار ارسال"),
        ("dispatched", "ارسال شد"),
        ("delivered", "تحویل تعمیرگاه"),
        ("returned", "مرجوعی قطعه"),
        ("rejected", "رد شده"),
        ("withdrawn", "انصراف فروشنده"),
    ]
    QUALITY = PartRequest.QUALITY
    DELIVERY_SPEED = [
        ("immediate", "ارسال فوری همین حالا"),
        ("today", "امروز"),
        ("tomorrow", "فردا"),
        ("date", "در تاریخ"),
    ]
    SHIPPING_METHOD = [
        ("pickup", "حضوری"),
        ("courier", "پیک موتوری"),
        ("post", "پست پیشتاز"),
        ("tipax", "تیپاکس"),
        ("mahex", "ماهکس"),
        ("bus", "اتوبوس"),
    ]

    part_request = models.ForeignKey(PartRequest, on_delete=models.CASCADE, related_name="offers")
    seller = models.ForeignKey(PartSeller, on_delete=models.CASCADE, related_name="offers")
    unit_price = models.DecimalField(max_digits=14, decimal_places=2)
    shipping_cost = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    quantity_available = models.PositiveIntegerField(default=1)
    quality = models.CharField(max_length=20, choices=QUALITY, default="any")
    manufacturer = models.CharField(max_length=140, blank=True)
    part_model = models.CharField(max_length=180, blank=True)
    color = models.CharField(max_length=80, blank=True)
    delivery_speed = models.CharField(max_length=20, choices=DELIVERY_SPEED, default="today")
    delivery_date = models.CharField(max_length=20, blank=True)
    shipping_method = models.CharField(max_length=20, choices=SHIPPING_METHOD, default="pickup")
    delivery_time = models.CharField(max_length=120, blank=True)
    warranty_days = models.PositiveIntegerField(default=0)
    warranty_terms = models.TextField(blank=True)
    price_valid_until = models.DateTimeField(null=True, blank=True, db_index=True)
    payment_status = models.CharField(
        max_length=16,
        choices=[("unpaid", "Not paid"), ("reported", "Payment reported"), ("confirmed", "Payment confirmed")],
        default="unpaid",
        db_index=True,
    )
    payment_amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    payment_method = models.CharField(max_length=20, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    payment_registered_at = models.DateTimeField(null=True, blank=True)
    payment_registered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="registered_part_market_payments")
    payment_confirmed_at = models.DateTimeField(null=True, blank=True)
    payment_confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="confirmed_part_market_payments")
    note = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default="pending", db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["unit_price", "created_at"]
        constraints = [
            models.UniqueConstraint(fields=["part_request", "seller"], name="unique_offer_per_seller_request")
        ]
        verbose_name = "پیشنهاد فروشنده"
        verbose_name_plural = "پیشنهادهای فروشندگان"

    @property
    def total_price(self):
        return (self.unit_price or 0) * (self.part_request.quantity or 0) + (self.shipping_cost or 0)

    def __str__(self):
        return f"{self.seller} - {self.part_request}"


class PartRequestChatMessage(TenantOwnedModel):
    # Chat history is owned by the workshop request; the selected participant
    # can legally be a seller from another tenant.
    cross_tenant_relation_fields = {"seller"}

    part_request = models.ForeignKey(PartRequest, on_delete=models.CASCADE, related_name="chat_messages")
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="part_request_chat_messages")
    seller = models.ForeignKey(PartSeller, on_delete=models.SET_NULL, null=True, blank=True, related_name="chat_messages")
    message = models.TextField()
    is_system = models.BooleanField(default=False, db_index=True)
    seen_by = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="seen_part_request_chat_messages")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["created_at"]
        verbose_name = "پیام چت درخواست قطعه"
        verbose_name_plural = "پیام‌های چت درخواست قطعه"

    def __str__(self):
        return f"{self.part_request_id} - {self.sender_id or 'system'}"


class AIRepairGuidance(TenantOwnedModel):
    repair = models.ForeignKey(Repair, on_delete=models.SET_NULL, null=True, blank=True, related_name="ai_guidances")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="ai_repair_guidances")
    question_hash = models.CharField(max_length=64, db_index=True)
    device_brand = models.CharField(max_length=120, blank=True)
    device_model = models.CharField(max_length=160, blank=True)
    issue_text = models.TextField()
    answer = models.TextField(blank=True)
    source = models.CharField(max_length=30, default="cache")
    request_count = models.PositiveIntegerField(default=1)
    likes = models.PositiveIntegerField(default=0)
    dislikes = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(fields=["organization", "user", "question_hash"], name="ai_guidance_user_question_unique")
        ]
        verbose_name = "راهنمای تعمیر با هوش مصنوعی"
        verbose_name_plural = "راهنماهای تعمیر با هوش مصنوعی"

    def __str__(self):
        return f"{self.device_brand} {self.device_model} - {self.question_hash[:8]}"


class InventoryCategory(TenantOwnedModel):
    title = models.CharField(max_length=140)
    icon = models.CharField(max_length=50, default="package")
    description = models.CharField(max_length=240, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title"]
        verbose_name = "دسته قطعه"
        verbose_name_plural = "دسته‌های قطعات"
        constraints = [models.UniqueConstraint(fields=["organization", "title"], name="inventory_org_category_unique")]

    def __str__(self):
        return self.title


class InventoryPart(TenantOwnedModel):
    QUALITY = [
        ("original", "اصلی"),
        ("high_copy", "های‌کپی"),
        ("copy", "کپی"),
        ("used", "استوک"),
        ("other", "سایر"),
    ]

    master_item = models.ForeignKey(
        "saas.PlatformCatalogItem",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="user_inventories",
        limit_choices_to={"item_type": "part_item"},
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_inventory_items",
    )
    legacy_category = models.ForeignKey(InventoryCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name="parts")
    seller = models.ForeignKey(PartSeller, on_delete=models.SET_NULL, null=True, blank=True, related_name="inventory_parts")
    legacy_sku = models.CharField(max_length=80, blank=True, db_index=True)
    legacy_name = models.CharField(max_length=180, default="")
    legacy_compatible_brands = models.CharField(max_length=240, blank=True)
    legacy_compatible_models = models.CharField(max_length=260, blank=True)
    legacy_has_color_variant = models.BooleanField(default=False)
    legacy_color_options = models.CharField(max_length=160, blank=True)
    legacy_quality = models.CharField(max_length=20, choices=QUALITY, default="other")
    selected_device_brand = models.CharField(max_length=120, blank=True)
    selected_device_model = models.CharField(max_length=180, blank=True)
    selected_color = models.CharField(max_length=80, blank=True)
    color_stock = models.JSONField(default=dict, blank=True, help_text="موجودی به تفکیک رنگ")
    part_image = models.ImageField(upload_to="inventory/parts/%Y/%m/", blank=True, null=True)
    warranty_days = models.PositiveIntegerField(default=0)
    serial_number = models.CharField(max_length=120, blank=True)
    imei = models.CharField(max_length=15, blank=True, db_index=True)
    location = models.CharField(max_length=120, blank=True)
    quantity = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    min_stock = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    avg_buy_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    sale_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    is_active = models.BooleanField(default=True)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["legacy_name"]
        verbose_name = "قطعه انبار"
        verbose_name_plural = "قطعات انبار"
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "organization",
                    "master_item",
                    "selected_device_brand",
                    "selected_device_model",
                    "selected_color",
                    "legacy_quality",
                ],
                condition=models.Q(master_item__isnull=False),
                name="invpart_org_master_var_uniq",
            ),
            models.CheckConstraint(condition=models.Q(quantity__gte=0), name="inventory_part_quantity_nonnegative"),
            models.CheckConstraint(condition=models.Q(min_stock__gte=0), name="inventory_part_min_stock_nonnegative"),
            models.CheckConstraint(condition=models.Q(avg_buy_price__gte=0), name="inventory_part_buy_price_nonnegative"),
            models.CheckConstraint(condition=models.Q(sale_price__gte=0), name="inventory_part_sale_price_nonnegative"),
        ]
        indexes = [
            models.Index(fields=["organization", "is_active"], name="invpart_org_active_idx"),
            models.Index(fields=["organization", "updated_at"], name="invpart_org_updated_idx"),
        ]

    @property
    def name(self):
        return self.master_item.name if self.master_item_id else self.legacy_name

    @property
    def sku(self):
        return self.master_item.sku_master if self.master_item_id else self.legacy_sku

    @property
    def category_title(self):
        if self.master_item_id:
            return self.master_item.category
        return self.legacy_category.title if self.legacy_category_id else ""

    @property
    def compatible_brands(self):
        if self.selected_device_brand:
            return self.selected_device_brand
        return self.master_item.compatible_brands if self.master_item_id else self.legacy_compatible_brands

    @property
    def compatible_models(self):
        if self.selected_device_model:
            return self.selected_device_model
        return self.master_item.compatible_models if self.master_item_id else self.legacy_compatible_models

    @property
    def has_color_variant(self):
        return self.master_item.has_color_variant if self.master_item_id else self.legacy_has_color_variant

    @property
    def color_options(self):
        return self.master_item.color_options if self.master_item_id else self.legacy_color_options

    @property
    def display_color(self):
        return self.selected_color or self.color_options

    @property
    def quality(self):
        if self.master_item_id and self.master_item.part_quality:
            return self.master_item.part_quality
        if self.legacy_quality and self.legacy_quality != "other":
            return self.legacy_quality
        return self.legacy_quality

    def get_quality_display(self):
        if self.master_item_id and self.master_item.part_quality:
            return self.master_item.part_quality
        if self.legacy_quality and self.legacy_quality != "other":
            return dict(self.QUALITY).get(self.legacy_quality, self.legacy_quality)
        return dict(self.QUALITY).get(self.legacy_quality, self.legacy_quality)

    @property
    def needs_reorder(self):
        return self.is_active and self.quantity <= self.min_stock

    @property
    def stock_value(self):
        return (self.quantity or 0) * (self.avg_buy_price or 0)

    def __str__(self):
        return f"{self.name} - {self.get_quality_display()}"


class InventoryMovement(TenantOwnedModel):
    KIND = [
        ("in", "خرید قطعه"),
        ("out", "فروش قطعه"),
        ("use", "مصرف برای تعمیر"),
        ("return", "برگشت به انبار"),
        ("return_supplier", "مرجوع به تأمین‌کننده"),
        ("replacement_in", "دریافت قطعه جایگزین"),
        ("adjust", "اصلاح موجودی"),
        ("scrap", "انتقال به ضایعات"),
    ]

    part = models.ForeignKey(InventoryPart, on_delete=models.CASCADE, related_name="movements")
    repair = models.ForeignKey(Repair, on_delete=models.SET_NULL, null=True, blank=True, related_name="inventory_movements")
    kind = models.CharField(max_length=20, choices=KIND)
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    unit_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    product_name = models.CharField(max_length=180, blank=True)
    parent_brand = models.CharField(max_length=120, blank=True)
    parent_model = models.CharField(max_length=180, blank=True)
    parent_category = models.CharField(max_length=160, blank=True)
    parent_part = models.CharField(max_length=180, blank=True)
    note = models.CharField(max_length=260, blank=True)
    inventory_invoice = models.ForeignKey(
        "billing.InventoryInvoice",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="movements",
    )
    stock_before = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    stock_after = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_inventory_movements",
    )
    reference = models.CharField(max_length=120, blank=True, db_index=True)
    color = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="inventory_movement_quantity_positive"),
            models.CheckConstraint(
                condition=(models.Q(stock_before__isnull=True) | models.Q(stock_before__gte=0)),
                name="inventory_movement_before_nonnegative",
            ),
            models.CheckConstraint(
                condition=(models.Q(stock_after__isnull=True) | models.Q(stock_after__gte=0)),
                name="inventory_movement_after_nonnegative",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "kind", "created_at"], name="invmove_org_kind_idx"),
            models.Index(fields=["part", "created_at"], name="invmove_part_date_idx"),
        ]
        verbose_name = "گردش قطعه"
        verbose_name_plural = "گردش قطعات"

    def __str__(self):
        return f"{self.part} - {self.get_kind_display()} - {self.quantity}"


class InventoryReturn(TenantOwnedModel):
    FLOW_TYPES = [
        ("purchase", "مرجوعی خرید به تأمین‌کننده"),
        ("sale", "مرجوعی فروش از مشتری"),
    ]
    DISPOSITIONS = [
        ("", "در انتظار تعیین تکلیف"),
        ("restock", "بازگشت به موجودی قابل فروش"),
        ("scrap", "انتقال به ضایعات و ثبت زیان"),
    ]
    REASONS = [
        ("defective", "قطعه معیوب است"),
        ("incompatible", "با دستگاه سازگار نیست"),
        ("wrong_item", "قطعه اشتباه ارسال شده"),
        ("damaged", "آسیب‌دیده تحویل شده"),
        ("quality", "کیفیت با سفارش مطابقت ندارد"),
        ("other", "سایر"),
    ]
    STATUS = [
        ("requested", "درخواست مرجوعی ثبت شد"),
        ("reviewing", "در حال بررسی تأمین‌کننده"),
        ("approved", "مرجوعی تأیید شد"),
        ("rejected", "مرجوعی رد شد"),
        ("replacement_sent", "قطعه جایگزین ارسال شد"),
        ("refunded", "وجه برگشت داده شد"),
        ("completed", "تعیین تکلیف و بسته شد"),
    ]
    RESOLUTIONS = [
        ("", "هنوز تعیین نشده"),
        ("refund", "استرداد وجه"),
        ("replacement", "ارسال قطعه جایگزین"),
        ("repair", "اصلاح یا تعمیر قطعه"),
        ("return_to_stock", "بازگشت قطعه به موجودی"),
        ("rejected", "رد درخواست"),
    ]

    part = models.ForeignKey(InventoryPart, on_delete=models.PROTECT, null=True, blank=True, related_name="return_cases")
    source_invoice_line = models.ForeignKey(
        "billing.InventoryInvoiceLine",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="return_cases",
    )
    return_invoice = models.OneToOneField(
        "billing.InventoryInvoice",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_return_case",
    )
    marketplace_offer = models.OneToOneField(
        PartOffer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="return_case",
    )
    supplier_party = models.ForeignKey(
        "billing.AccountParty",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_returns",
    )
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    flow_type = models.CharField(max_length=20, choices=FLOW_TYPES, default="purchase", db_index=True)
    disposition = models.CharField(max_length=20, choices=DISPOSITIONS, blank=True, db_index=True)
    loss_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    reason = models.CharField(max_length=30, choices=REASONS, default="defective")
    reason_note = models.TextField(blank=True)
    status = models.CharField(max_length=30, choices=STATUS, default="requested", db_index=True)
    resolution = models.CharField(max_length=30, choices=RESOLUTIONS, blank=True)
    supplier_note = models.TextField(blank=True)
    workshop_note = models.TextField(blank=True)
    stock_removed = models.BooleanField(default=False)
    stock_restored = models.BooleanField(default=False)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="requested_inventory_returns",
    )
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_inventory_returns",
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-requested_at", "-id"]
        verbose_name = "مرجوعی قطعه"
        verbose_name_plural = "مرجوعی‌های قطعات"

    @property
    def seller_name(self):
        if self.marketplace_offer_id and self.marketplace_offer.seller_id:
            return self.marketplace_offer.seller.name
        return self.supplier_party.name if self.supplier_party_id else "تأمین‌کننده"

    def __str__(self):
        return f"مرجوعی {self.pk or '-'} - {self.get_status_display()}"


class RepairFinancialSetting(TenantOwnedModel):
    PROFIT_MODE = [
        ("amount", "مبلغ ثابت"),
        ("percent", "درصد از قیمت خرید"),
    ]

    part_profit_mode = models.CharField(max_length=20, choices=PROFIT_MODE, default="amount")
    default_part_profit_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    weekly_debt_sms_enabled = models.BooleanField(
        default=False,
        help_text="ارسال خودکار یادآوری بدهی حداکثر یک بار در هر هفت روز",
    )
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def current(cls):
        obj, _ = cls.all_objects.get_or_create(pk=1, defaults={"organization_id": None})
        if obj.organization_id is not None:
            obj.organization_id = None
            obj.save(update_fields=["organization", "updated_at"])
        return obj

    def __str__(self):
        return "تنظیمات مالی تعمیرگاه"


class RepairNotification(TenantOwnedModel):
    KIND = [
        ("ready_customer", "اعلان آماده تحویل به مشتری"),
        ("waiting_part_customer", "اعلان وضعیت درخواست قطعه"),
        ("waiting_part_supplier", "اعلان تامین قطعه در پنل فروشندگان"),
        ("part_offer_received", "پیشنهاد قیمت قطعه"),
        ("part_offer_accepted", "پذیرش پیشنهاد قطعه"),
        ("waiting_coordination_customer", "هماهنگی با مشتری برای تعمیر"),
        ("customer_paid", "پرداخت مشتری"),
        ("courier_requested", "درخواست پیک"),
        ("discount_used", "استفاده از کد تخفیف"),
        ("pay_on_delivery", "نسیه یا پرداخت در محل"),
        ("courier_dispatched", "اعلام حرکت پیک"),
        ("pickup_fee_pending", "در انتظار پرداخت کرایه پیک"),
        ("pickup_fee_paid", "پرداخت کرایه پیک"),
        ("online_request_verified", "اعتبارسنجی تعمیرات آنلاین"),
        ("repair_received_sms", "ارسال مجدد قبض"),
        ("repair_success_ready", "تعمیر موفق و آماده تحویل"),
        ("repair_failed_ready", "تعمیر ناموفق و آماده تحویل"),
        ("repair_no_action_ready", "بدون اقدام و آماده تحویل"),
        ("delivery_proxy_verification", "اعتبارسنجی تحویل به غیر"),
        ("delivered_warranty_sms", "تحویل و گارانتی"),
        ("warranty_expiring", "یادآوری پایان گارانتی"),
        ("warranty_claim", "مراجعه گارانتی"),
        ("warranty_renewed", "تمدید گارانتی"),
        ("warranty_voided", "ابطال گارانتی"),
        ("debt_reminder", "یادآوری بدهی"),
        ("check_due", "سررسید چک"),
        ("check_returned", "چک برگشتی"),
        ("subscription_expiring", "پایان دوره پنل یا ماژول"),
        ("payment_success", "پرداخت موفق"),
        ("card_transfer_account", "ارسال اطلاعات کارت‌به‌کارت"),
        ("personal_payment_success", "پرداخت موفق لینک شخصی"),
        ("account_settled", "تشکر بابت تسویه حساب"),
        ("custom_sms", "پیامک دستی یا گزارش عملیاتی"),
    ]
    CHANNEL = [
        ("internal", "داخلی"),
        ("sms", "پیامک"),
        ("call", "تماس"),
        ("whatsapp", "واتساپ"),
    ]
    DELIVERY_STATUS = [
        ("queued", "در صف ارسال"),
        ("submitted", "تحویل‌شده به سرویس / در انتظار نتیجه"),
        ("sent", "ارسال‌شده"),
        ("failed", "ناموفق"),
        ("manual_done", "پیگیری دستی انجام شد"),
    ]

    repair = models.ForeignKey(Repair, on_delete=models.CASCADE, null=True, blank=True, related_name="notifications")
    kind = models.CharField(max_length=40, choices=KIND)
    channel = models.CharField(max_length=20, choices=CHANNEL, default="internal")
    recipient = models.CharField(max_length=200)
    message = models.TextField()
    # Signed public tracking routes include tenant-routing metadata and can be
    # longer than Django's URLField default (200 characters).  The full URL is
    # required for SMS queueing; truncating it would create a broken link.
    link = models.URLField(blank=True, max_length=500)
    template_code = models.CharField(max_length=80, blank=True)
    send_mode = models.CharField(max_length=20, choices=[("text", "متن عادی"), ("pattern", "پترن خدماتی")], default="text")
    pattern_code = models.CharField(max_length=120, blank=True)
    pattern_params = models.JSONField(default=dict, blank=True)
    delivery_status = models.CharField(max_length=20, choices=DELIVERY_STATUS, default="queued")
    provider_message_id = models.CharField(max_length=120, blank=True)
    provider_cost_toman = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    wallet_charged_toman = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    wallet_balance_before_toman = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    wallet_balance_after_toman = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    provider_balance_before = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    provider_balance_after = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    provider_balance_unit = models.CharField(max_length=20, blank=True)
    provider_status_checked_at = models.DateTimeField(null=True, blank=True)
    wallet_charged_at = models.DateTimeField(null=True, blank=True)
    # Keep a database-side default as well as Django's default. During a
    # rolling deploy, an older web/worker process may insert notifications
    # before it knows about this column; PostgreSQL must treat that as zero,
    # not reject the insert with NOT NULL.
    wallet_refunded_toman = models.DecimalField(max_digits=12, decimal_places=2, default=0, db_default=0)
    wallet_refunded_at = models.DateTimeField(null=True, blank=True)
    error_message = models.CharField(max_length=300, blank=True)
    manual_note = models.CharField(max_length=300, blank=True)
    is_sent = models.BooleanField(default=False)
    sent_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["organization", "channel", "created_at"], name="notif_org_channel_created"),
            models.Index(fields=["organization", "channel", "delivery_status", "created_at"], name="notif_org_status_created"),
        ]

    @property
    def can_manual_resend(self):
        if self.channel != "sms" or self.delivery_status in {"sent", "manual_done"}:
            return False
        if self.delivery_status == "failed":
            return True
        return self.created_at <= timezone.now() - timedelta(minutes=10)

    @property
    def manual_resend_wait_seconds(self):
        if self.delivery_status in {"sent", "manual_done", "failed"}:
            return 0
        remaining = (self.created_at + timedelta(minutes=10) - timezone.now()).total_seconds()
        return max(int(remaining), 0)

    def __str__(self):
        return f"{self.get_kind_display()} - {self.repair.code if self.repair_id else self.recipient}"


class WarrantyPlan(TenantOwnedModel):
    COVERAGE_KIND = [
        ("service", "فقط اجرت/خدمات"),
        ("part", "فقط قطعه تعویضی"),
        ("service_part", "اجرت و قطعه"),
    ]

    title = models.CharField(max_length=160, unique=True)
    duration_days = models.PositiveIntegerField(default=7)
    coverage_kind = models.CharField(max_length=20, choices=COVERAGE_KIND, default="service")
    terms = models.TextField(blank=True)
    exclusions = models.TextField(default="ضربه، آب‌خوردگی، نوسان برق، دستکاری، باز شدن دستگاه توسط شخص دیگر و ایراد جدید شامل گارانتی نیست.")
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_default", "title"]
        verbose_name = "طرح گارانتی"
        verbose_name_plural = "طرح‌های گارانتی"

    def __str__(self):
        return f"{self.title} - {self.duration_days} روز"


class RepairWarranty(TenantOwnedModel):
    STATUS = [
        ("active", "فعال"),
        ("expired", "منقضی"),
        ("void", "باطل‌شده"),
        ("claimed", "دارای مراجعه"),
        ("resolved", "رسیدگی‌شده"),
    ]

    repair = models.OneToOneField(Repair, on_delete=models.CASCADE, related_name="warranty")
    plan = models.ForeignKey(WarrantyPlan, on_delete=models.SET_NULL, null=True, blank=True, related_name="warranties")
    code = models.CharField(max_length=24, unique=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default="active")
    start_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField()
    covered_items = models.TextField(blank=True)
    terms_snapshot = models.TextField(blank=True)
    exclusions_snapshot = models.TextField(blank=True)
    void_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-end_date", "-created_at"]
        verbose_name = "گارانتی تعمیر"
        verbose_name_plural = "گارانتی‌های تعمیر"

    @property
    def is_active_now(self):
        return self.status in {"active", "claimed"} and self.end_date >= timezone.localdate()

    @property
    def days_remaining(self):
        return max((self.end_date - timezone.localdate()).days, 0)

    def save(self, *args, **kwargs):
        if not self.code:
            base = self.repair.code or str(self.repair_id)
            self.code = f"WR{base}"[:24]
        if self.end_date and self.end_date < timezone.localdate() and self.status == "active":
            self.status = "expired"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.repair.code}"


class WarrantyClaim(TenantOwnedModel):
    STATUS = [
        ("open", "باز"),
        ("accepted", "پذیرفته‌شده"),
        ("rejected", "ردشده"),
        ("resolved", "حل‌شده"),
    ]

    warranty = models.ForeignKey(RepairWarranty, on_delete=models.CASCADE, related_name="claims")
    related_repair = models.ForeignKey(Repair, on_delete=models.SET_NULL, null=True, blank=True, related_name="warranty_claims")
    status = models.CharField(max_length=20, choices=STATUS, default="open")
    customer_issue = models.TextField()
    inspection_result = models.TextField(blank=True)
    resolution = models.TextField(blank=True)
    covered_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    received_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-received_at"]
        verbose_name = "مراجعه گارانتی"
        verbose_name_plural = "مراجعات گارانتی"

    def save(self, *args, **kwargs):
        if self.status == "resolved" and not self.resolved_at:
            self.resolved_at = timezone.now()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.warranty.code} - {self.get_status_display()}"


class WarrantyRenewal(TenantOwnedModel):
    warranty = models.ForeignKey(RepairWarranty, on_delete=models.CASCADE, related_name="renewals")
    previous_end_date = models.DateField()
    new_end_date = models.DateField()
    extension_days = models.PositiveIntegerField()
    note = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="warranty_renewals",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "تمدید گارانتی"
        verbose_name_plural = "تمدیدهای گارانتی"

    def __str__(self):
        return f"{self.warranty.code}: {self.previous_end_date} تا {self.new_end_date}"


class SmsProviderSetting(TenantOwnedModel):
    PROVIDER = [
        ("manual", "ارسال دستی / ثبت پیگیری"),
        ("mock", "حالت تست داخلی"),
        ("melipayamak", "ملی پیامک"),
        ("maxsms", "مکس اس ام اس"),
        ("smsir", "SMS.ir"),
        ("kavenegar", "کاوه‌نگار"),
    ]
    CONNECTION_STATUS = [
        ("unknown", "بررسی نشده"),
        ("connected", "متصل"),
        ("error", "خطا"),
    ]
    CREDIT_UNIT = [
        ("unknown", "نامشخص"),
        ("sms", "تعداد پیامک"),
        ("rial", "ریال"),
        ("toman", "تومان"),
    ]

    provider = models.CharField(max_length=30, choices=PROVIDER, default="mock")
    sender_number = models.CharField(max_length=40, blank=True)
    api_username = models.CharField(max_length=160, blank=True, help_text="برای ملی پیامک: نام کاربری پنل")
    api_secret = models.CharField(max_length=260, blank=True, help_text="رمز عبور یا API Secret؛ در production ترجیحاً از env خوانده شود")
    api_key = models.CharField(max_length=260, blank=True, help_text="برای مکس اس ام اس: Access Key / API Key")
    api_base_url = models.URLField(blank=True, help_text="اختیاری؛ فقط برای endpoint سفارشی")
    credit_api_url = models.URLField(blank=True, help_text="اختیاری؛ فقط برای endpoint موجودی سفارشی")
    dry_run = models.BooleanField(default=True)
    default_country_prefix = models.CharField(max_length=8, default="98")
    sms_unit_price_toman = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="قیمت پیش‌فرض هر پیامک وقتی پنل هزینه دقیق را با موجودی ریالی/تومانی برنگرداند.",
    )
    last_credit_balance = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    last_credit_unit = models.CharField(max_length=20, choices=CREDIT_UNIT, default="unknown")
    last_credit_checked_at = models.DateTimeField(null=True, blank=True)
    last_connection_status = models.CharField(max_length=20, choices=CONNECTION_STATUS, default="unknown")
    last_error = models.CharField(max_length=500, blank=True)
    ticket_sms_on_create = models.BooleanField(default=False)
    ticket_sms_on_reply = models.BooleanField(default=False)
    ticket_sms_on_close = models.BooleanField(default=False)
    ticket_admin_phone = models.CharField(max_length=20, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def current(cls):
        # The provider is platform-owned and stored in the default operational
        # schema. Looking it up in a workshop schema silently created a mock
        # provider, making panel messages look sent while only OTP was real.
        provider_schema = getattr(connection, "schema_name", "") or "public"
        provider_context = None
        if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.vendor == "postgresql":
            from django.apps import apps
            from django_tenants.utils import schema_context

            public_schema = getattr(settings, "PUBLIC_SCHEMA_NAME", "public")
            with schema_context(public_schema):
                Organization = apps.get_model("saas", "Organization")
                provider_schema = (
                    Organization.objects.filter(is_default=True)
                    .exclude(schema_name="")
                    .values_list("schema_name", flat=True)
                    .first()
                    or "iranfixit_default"
                )
            provider_context = schema_context(provider_schema)

        if provider_context is None:
            from contextlib import nullcontext
            provider_context = nullcontext()
        with provider_context:
            obj, _ = cls.all_objects.get_or_create(pk=1, defaults={"organization_id": None})
            if obj.organization_id is not None:
                obj.organization_id = None
                obj.save(update_fields=["organization", "updated_at"])
        # Django model instances do not retain PostgreSQL search_path.
        obj._iranfixit_provider_schema = provider_schema
        return obj

    def __str__(self):
        return self.get_provider_display()


class SmsTemplate(TenantOwnedModel):
    CODE = [
            ("otp_registration", "کد احراز ثبت‌نام"),
            ("password_reset_code", "اعتبارسنجی فراموشی رمز ۶ رقمی"),
            ("repair_estimate_verification", "کد احراز استعلام هزینه"),
            ("auction_seller_verification", "کد احراز مزایده"),
            ("online_repair_verification", "اعتبارسنجی تعمیرات آنلاین"),
            ("theft_report_registered", "ثبت گزارش سرقت"),
            ("theft_report_verification", "اعتبارسنجی سرقت ۵ رقمی"),
            ("delivery_proxy_verification", "اعتبارسنجی تحویل به غیر"),
            ("theft_report_tracking", "لینک پیگیری گزارش سرقت"),
            ("repair_received", "پذیرش جدید"),
            ("repair_received_multi", "پذیرش چند دستگاه"),
            ("repair_status_changed", "تغییر وضعیت پذیرش"),
            ("repair_status_changed_with_amount", "تغییر وضعیت پذیرش با مبلغ"),
            ("repair_ready_without_amount", "آماده تحویل بدون مبلغ"),
            ("repair_success_ready", "تعمیر موفق و آماده تحویل"),
            ("repair_failed_ready", "تعمیر ناموفق و آماده تحویل"),
            ("repair_success_customer_with_amount", "تعمیر موفق و آماده تحویل با قیمت برای مشتری"),
            ("repair_success_customer_without_amount", "تعمیر موفق و آماده تحویل بدون قیمت برای مشتری"),
            ("repair_success_colleague_with_amount", "تعمیر موفق و آماده تحویل با قیمت برای همکار"),
            ("repair_success_colleague_without_amount", "تعمیر موفق و آماده تحویل بدون قیمت برای همکار"),
            ("repair_no_action_ready", "بدون اقدام و آماده تحویل"),
            ("repair_coordination", "هماهنگی برای ادامه تعمیر"),
            ("repair_failed_auction", "دعوت مشتری برای شرکت در مزایده هنگام تحویل"),
            ("waiting_part_customer", "اعلان وضعیت درخواست قطعه"),
            ("delivery_customer_with_amount", "تحویل به مشتری با مبلغ"),
            ("delivery_customer_without_amount", "تحویل به مشتری بدون مبلغ"),
            ("delivery_colleague_with_amount", "تحویل گوشی به همکار با مبلغ دریافتی"),
            ("delivery_colleague_without_amount", "تحویل گوشی به همکار بدون مبلغ دریافتی"),
            ("card_transfer_account", "پرداخت کارت‌به‌کارت هزینه تعمیر"),
            ("outsource_referred", "دریافت گوشی واسپاری از همکار"),
            ("courier_request", "درخواست پیک"),
            ("courier_handoff_workshop", "تحویل از تعمیرگاه به پیک"),
            ("courier_pickup_customer", "دریافت دستگاه مشتری توسط پیک"),
            ("payment_success", "پرداخت موفق"),
            ("account_settled", "تشکر بابت تسویه حساب"),
            ("check_due", "سررسید چک"),
            ("check_due_week", "اعلام سررسید چک یک هفته قبل"),
            ("check_returned", "اطلاع چک برگشتی"),
            ("check_collected", "اعلام وصول چک"),
            ("personal_payment_success", "پرداخت موفق درگاه شخصی تعمیرگاه"),
            ("saas_payment_success", "پرداخت موفق خرید از SaaS"),
            ("customer_account_payment_link", "خلاصه حساب مشتری همراه لینک پرداخت"),
            ("account_balance", "اعلان وضعیت معین شخص پس از تراکنش مالی"),
            ("ready_customer", "آماده تحویل"),
            ("delivered_warranty", "تحویل و گارانتی"),
            ("warranty_renewed", "تمدید گارانتی"),
            ("warranty_claim_registered", "ثبت مراجعه گارانتی"),
            ("warranty_voided", "ابطال گارانتی"),
            ("delivery_account_summary", "خلاصه حساب هنگام تحویل"),
            ("customer_survey_invite", "دعوت مشتری به نظرسنجی پس از تحویل"),
            ("warranty_expiring", "یادآوری پایان گارانتی"),
            ("debt_reminder", "اعلان بدهی خودکار"),
            ("subscription_expiring", "نزدیک‌شدن پایان دوره پنل یا ماژول"),
            ("workshop_information_customer", "ارسال اطلاعات تعمیرگاه به مشتری"),
            ("courier_request_workshop", "درخواست ارسال با پیک برای تعمیرگاه"),
            ("courier_request_driver", "درخواست ارسال با پیک برای پیک"),
            ("courier_customer_delivered", "تحویل کالا به مشتری"),
            ("auction_status", "اعلان وضعیت مزایده"),
            ("theft_status", "اعلان وضعیت سرقت"),
            ("auction_registered", "لینک پیگیری مزایده پس از ثبت موفق"),
            ("online_repair_registered", "لینک پیگیری استعلام هزینه پس از ثبت موفق"),
            ("ticket_created", "ثبت تیکت پشتیبانی"),
            ("ticket_reply", "پاسخ تیکت پشتیبانی"),
            ("ticket_reply_admin", "پاسخ ادمین به تیکت پشتیبانی"),
            ("ticket_closed", "بسته‌شدن تیکت پشتیبانی"),
            ("custom", "متن دستی"),
        ]
    SEND_MODE = [("text", "متن عادی"), ("pattern", "پترن خدماتی")]
    CONTROL_POLICY = [
        ("tenant", "اختیار با تعمیرگاه"),
        ("platform", "اجباری توسط سوپرادمین"),
    ]

    code = models.CharField(max_length=80, choices=CODE)
    title = models.CharField(max_length=160)
    send_mode = models.CharField(max_length=20, choices=SEND_MODE, default="text")
    pattern_code = models.CharField(max_length=120, blank=True, help_text="کد پترن/Body ID پنل پیامک")
    pattern_variables = models.CharField(max_length=500, blank=True, help_text="ترتیب متغیرها به‌صورت خودکار از متن پترن استخراج می‌شود؛ مانند customer_name,repair_code")
    body = models.TextField(help_text="متغیرهای پترن باید بین علامت درصد باشند؛ مانند %customer_name%، %repair_code% و %verification_code%.")
    is_active = models.BooleanField(default=True)
    send_automatically = models.BooleanField(default=False)
    control_policy = models.CharField(max_length=20, choices=CONTROL_POLICY, default="tenant")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]
        verbose_name = "قالب پیامک"
        verbose_name_plural = "قالب‌های پیامک"
        constraints = [
            models.UniqueConstraint(fields=["organization", "code"], name="sms_template_org_code_unique"),
            models.UniqueConstraint(fields=["code"], condition=models.Q(organization__isnull=True), name="sms_template_public_code_unique"),
        ]

    def __str__(self):
        return self.title


class SmsScenarioPreference(TenantOwnedModel):
    SEND_MODE = [("inherit", "طبق تنظیم سراسری"), ("text", "متن عادی"), ("pattern", "پترن خدماتی")]

    scenario_code = models.CharField(max_length=80, choices=SmsTemplate.CODE)
    is_enabled = models.BooleanField(default=True)
    send_automatically = models.BooleanField(default=True)
    send_mode = models.CharField(max_length=20, choices=SEND_MODE, default="inherit")
    pattern_code_override = models.CharField(max_length=120, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["scenario_code"]
        constraints = [
            models.UniqueConstraint(fields=["organization", "scenario_code"], name="sms_scenario_org_code_unique"),
        ]
        verbose_name = "تنظیم پیامک رویداد"
        verbose_name_plural = "تنظیمات پیامک رویدادها"

    def __str__(self):
        return f"{self.organization_id or '-'} - {self.get_scenario_code_display()}"


class CustomerSmsPreference(TenantOwnedModel):
    """Per-customer overrides of the tenant's event-level SMS defaults.

    ``inherit`` preserves the workshop default; explicit allow/disable choices
    are scoped to both the tenant and its CRM customer.
    """

    STATE = [
        ("inherit", "طبق پیش‌فرض تعمیرگاه"),
        ("enabled", "ارسال شود"),
        ("disabled", "ارسال نشود"),
    ]

    customer = models.ForeignKey("customers.Customer", on_delete=models.CASCADE, related_name="sms_preferences")
    scenario_code = models.CharField(max_length=80)
    state = models.CharField(max_length=12, choices=STATE, default="inherit")
    modified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="modified_customer_sms_preferences",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["scenario_code"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "customer", "scenario_code"],
                name="cust_sms_pref_org_customer_event_uniq",
            ),
        ]
        indexes = [models.Index(fields=["organization", "customer"], name="cust_sms_pref_org_cust_idx")]
        verbose_name = "تنظیم پیامک مشتری"
        verbose_name_plural = "تنظیمات پیامک مشتریان"

    def clean(self):
        super().clean()
        customer_organization_id = getattr(self.customer, "organization_id", None)
        if self.organization_id and customer_organization_id != self.organization_id:
            raise ValidationError({"customer": "مشتری باید متعلق به همین تعمیرگاه باشد."})

    def save(self, *args, **kwargs):
        if self.organization_id and self.customer_id:
            from customers.models import Customer
            customer_org_id = Customer.all_objects.filter(pk=self.customer_id).values_list("organization_id", flat=True).first()
            if customer_org_id != self.organization_id:
                raise ValidationError({"customer": "مشتری باید متعلق به همین تعمیرگاه باشد."})
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.customer_id} - {self.scenario_code}: {self.state}"


class TheftReportPayment(TenantOwnedModel):
    PURPOSE_CHOICES = [("registration", "ثبت گزارش سرقت"), ("renewal", "تمدید هشدار سرقت")]
    STATUS_CHOICES = [
        ("created", "ایجاد شده"),
        ("pending", "در انتظار نتیجه"),
        ("paid", "پرداخت موفق"),
        ("failed", "ناموفق"),
        ("canceled", "لغو شده"),
        ("expired", "منقضی شده"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    purpose = models.CharField(max_length=20, choices=PURPOSE_CHOICES, default="registration", db_index=True)
    imei = models.CharField(max_length=15, db_index=True)
    customer_name = models.CharField(max_length=180)
    customer_phone = models.CharField(max_length=20, db_index=True)
    gateway_setting = models.ForeignKey(
        "billing.PaymentGatewaySetting", on_delete=models.PROTECT, related_name="theft_report_transactions"
    )
    gateway_code = models.CharField(max_length=20)
    amount_toman = models.DecimalField(max_digits=14, decimal_places=2)
    service_amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    reward_amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    order_id = models.CharField(max_length=32, unique=True, default=generate_theft_payment_order_id, editable=False)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="created", db_index=True)
    authority = models.CharField(max_length=180, blank=True)
    token = models.CharField(max_length=300, blank=True)
    reference_id = models.CharField(max_length=180, blank=True)
    sale_reference_id = models.CharField(max_length=180, blank=True)
    card_pan = models.CharField(max_length=80, blank=True)
    protected_form_payload = models.TextField(blank=True)
    request_payload = models.JSONField(default=dict, blank=True)
    response_payload = models.JSONField(default=dict, blank=True)
    callback_payload = models.JSONField(default=dict, blank=True)
    failure_message = models.CharField(max_length=500, blank=True)
    notification_error = models.CharField(max_length=500, blank=True)
    notification_claimed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    notification_sent_at = models.DateTimeField(null=True, blank=True)
    callback_attempts = models.PositiveIntegerField(default=0)
    last_callback_at = models.DateTimeField(null=True, blank=True, db_index=True)
    reconciliation_required = models.BooleanField(default=False, db_index=True)
    report = models.OneToOneField(
        "devices.ImeiReport", on_delete=models.SET_NULL, null=True, blank=True, related_name="payment_transaction"
    )
    renewal_report = models.ForeignKey(
        "devices.ImeiReport", on_delete=models.SET_NULL, null=True, blank=True, related_name="renewal_payments"
    )
    renewal_months = models.PositiveSmallIntegerField(default=0)
    paid_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["imei", "status", "created_at"], name="repair_theftpay_imei_status"),
            models.Index(fields=["gateway_code", "created_at"], name="repair_theftpay_gateway"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["imei"],
                condition=models.Q(status__in=["created", "pending"]),
                name="repairs_unique_open_theft_payment",
            ),
        ]
        verbose_name = "پرداخت گزارش سرقت"
        verbose_name_plural = "پرداخت‌های گزارش سرقت"

    @property
    def amount_rial(self):
        return int(self.amount_toman * 10)

    def get_purpose_display(self):
        return dict(self.PURPOSE_CHOICES).get(self.purpose, "ثبت گزارش سرقت")

    def set_form_payload(self, payload):
        self.protected_form_payload = encrypt_theft_payment_payload(payload)

    def get_form_payload(self):
        return decrypt_theft_payment_payload(self.protected_form_payload)

    def save(self, *args, **kwargs):
        if not self.order_id:
            self.order_id = generate_theft_payment_order_id()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.order_id or self.public_id} - {self.imei}"


class CustomerRepairRequest(TenantOwnedModel):
    PAYMENT_METHOD = [
        ("gateway", "درگاه پرداخت"),
        ("on_delivery", "پرداخت در محل"),
    ]
    PICKUP_FEE_POLICY = [
        ("customer", "کرایه پیک جداگانه و به عهده مشتری"),
        ("workshop_free", "رایگان برای مشتری؛ هزینه با تعمیرگاه"),
    ]
    PICKUP_FEE_STATUS = [
        ("not_required", "بدون نیاز به پرداخت"),
        ("pending", "در انتظار پرداخت"),
        ("postpaid", "پس‌پرداخت در فاکتور"),
        ("paid", "پرداخت شده"),
        ("failed", "ناموفق"),
    ]

    repair = models.OneToOneField(Repair, on_delete=models.CASCADE, related_name="customer_request")
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHOD, blank=True)
    discount_code = models.CharField(max_length=50, blank=True)
    courier_requested = models.BooleanField(default=False)
    pickup_fee_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    pickup_fee_policy = models.CharField(max_length=30, choices=PICKUP_FEE_POLICY, default="customer")
    pickup_fee_payment_status = models.CharField(max_length=20, choices=PICKUP_FEE_STATUS, default="not_required")
    pickup_fee_paid_at = models.DateTimeField(null=True, blank=True)
    pickup_fee_tracking_code = models.CharField(max_length=80, blank=True)
    pickup_fee_note = models.CharField(max_length=240, blank=True)
    pickup_date_choice = models.CharField(max_length=20, blank=True)
    pickup_address = models.TextField(blank=True)
    pickup_address_map = models.TextField(blank=True)
    pickup_address_detail = models.CharField(max_length=260, blank=True)
    pickup_date = models.CharField(max_length=20, blank=True)
    pickup_time = models.CharField(max_length=20, blank=True)
    pickup_lat = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    pickup_lng = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    pickup_eta_minutes = models.PositiveIntegerField(default=0)
    courier_dispatched_at = models.DateTimeField(null=True, blank=True)
    courier_eta_minutes = models.PositiveIntegerField(default=0)
    courier_terms_accepted_at = models.DateTimeField(null=True, blank=True)
    courier_terms_version = models.CharField(max_length=40, blank=True)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def pickup_fee_required(self):
        return bool(self.courier_requested and self.pickup_fee_amount and self.pickup_fee_amount > 0)

    @property
    def pickup_fee_paid(self):
        return self.pickup_fee_payment_status == "paid"

    @property
    def courier_order_confirmed(self):
        return self.courier_requested and (
            not self.pickup_fee_required
            or self.pickup_fee_payment_status in {"paid", "postpaid"}
        )

    def __str__(self):
        return f"{self.repair.code} - {self.get_payment_method_display() or 'در انتظار'}"



class IranProvince(models.Model):
    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(max_length=90, unique=True, allow_unicode=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name = "استان ایران"
        verbose_name_plural = "استان‌های ایران"

    def __str__(self):
        return self.name


class IranCity(models.Model):
    province = models.ForeignKey(IranProvince, on_delete=models.CASCADE, related_name="cities")
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=130, allow_unicode=True)

    class Meta:
        ordering = ["province__sort_order", "name"]
        unique_together = [("province", "name")]
        verbose_name = "شهر ایران"
        verbose_name_plural = "شهرهای ایران"

    def __str__(self):
        return f"{self.name}، {self.province.name}"


class WorkshopProfile(TenantOwnedModel):
    COURIER_FEE_POLICY = [
        ("customer", "کرایه پیک جداگانه و به عهده مشتری"),
        ("workshop_free", "رایگان برای مشتری؛ هزینه با تعمیرگاه"),
    ]

    name = models.CharField(max_length=180, default="ایران فیکسیت")
    brand_name = models.CharField(max_length=180, blank=True)
    owner_name = models.CharField(max_length=160, blank=True)
    national_id = models.CharField(max_length=10, blank=True, validators=[NATIONAL_CODE_VALIDATOR])
    economic_code = models.CharField(max_length=40, blank=True)
    license_number = models.CharField(max_length=40, blank=True, validators=[LICENSE_NUMBER_VALIDATOR])
    license_start_date = models.CharField(max_length=20, blank=True, help_text="تاریخ شروع جواز کسب به شمسی؛ اختیاری")
    mobile = models.CharField(max_length=30, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    support_phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    website = models.CharField(max_length=160, blank=True)
    province = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=80, blank=True)
    address = models.TextField(blank=True)
    address_from_map = models.TextField(blank=True)
    address_detail = models.CharField(max_length=260, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    map_link = models.CharField(max_length=500, blank=True)
    map_lat = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    map_lng = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    sms_credit_balance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    panel_expires_at = models.CharField(max_length=20, blank=True)
    working_hours = models.CharField(max_length=220, blank=True)
    about_workshop = models.TextField(blank=True)
    logo_image = models.ImageField(upload_to="workshops/logos/", blank=True)
    cover_image = models.ImageField(upload_to="workshops/covers/", blank=True)
    logo_image_status = models.CharField(max_length=20, choices=[("none", "بدون تصویر"), ("pending", "در انتظار تأیید"), ("approved", "تأیید شده"), ("rejected", "رد شده")], default="approved", db_index=True)
    cover_image_status = models.CharField(max_length=20, choices=[("none", "بدون تصویر"), ("pending", "در انتظار تأیید"), ("approved", "تأیید شده"), ("rejected", "رد شده")], default="approved", db_index=True)
    warranty_terms = models.TextField(blank=True)
    acceptance_rules = models.TextField(default="""قوانین تعمیر و پذیرش سونی تل
تعمیرگاه فقط مسئول ایرادهای ثبت‌شده در رسید پذیرش است.
مسئولیت بکاپ‌گیری از اطلاعات، رمزها و حساب‌های کاربری دستگاه با مشتری است.
در صورت انصراف مشتری پس از عیب‌یابی، هزینه بررسی و باز و بست قابل دریافت است.
قطعات تعویضی و اجرت تعمیر پس از تایید مشتری قابل مطالبه است.
گارانتی فقط شامل همان تعمیر انجام‌شده است و شامل ضربه، آب‌خوردگی، نوسان برق، دستکاری و ایراد جدید نمی‌شود.
تحویل دستگاه فقط با ارائه شماره قبض یا احراز هویت مالک انجام می‌شود.
پس از اعلام آماده تحویل، نگهداری طولانی دستگاه می‌تواند مشمول هزینه انبارداری شود.
رسید پذیرش بدون شماره قبض معتبر نیست.""")
    invoice_footer = models.TextField(blank=True)
    default_delivery_note = models.TextField(blank=True)
    courier_enabled = models.BooleanField(default=True)
    courier_fee = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    courier_fee_policy = models.CharField(max_length=30, choices=COURIER_FEE_POLICY, default="customer")
    courier_fee_customer_can_choose = models.BooleanField(default=False)
    courier_terms = models.TextField(default="""درخواست پیک فقط پس از تعمیر موفق و تعیین مبلغ نهایی فعال می‌شود.
هزینه تعمیر و کرایه پیک باید پیش از انتشار مأموریت پیک از درگاه اختصاصی تعمیرگاه پرداخت شود.
مشتری باید نشانی و مختصات تحویل را صحیح ثبت کند و هنگام تحویل پاسخ‌گو باشد.
پس از تحویل دستگاه از تعمیرگاه به پیک، وضعیت مأموریت در سامانه ثبت و قابل پیگیری است.
مسئولیت پیک از لحظه ثبت تحویل دستگاه به پیک تا ثبت تحویل به مشتری مطابق قوانین و شرایط خدمت است.""")
    return_grace_days = models.PositiveIntegerField(default=7)
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def for_organization(cls, organization):
        if organization:
            scoped = cls.all_objects.filter(organization_id=organization.id).order_by("id").first()
            if scoped:
                return scoped

            defaults = {
                "name": getattr(organization, "name", "") or "تعمیرگاه",
                "brand_name": getattr(organization, "name", "") or "",
            }
            owner = getattr(organization, "owner", None)
            if owner:
                defaults["owner_name"] = owner.get_full_name() or owner.username

            organization_schema = getattr(organization, "schema_name", "")
            current_schema = getattr(connection, "schema_name", "")
            if (
                organization_schema
                and organization_schema != current_schema
                and connection.vendor == "postgresql"
                and getattr(settings, "ENABLE_DJANGO_TENANTS", False)
            ):
                try:
                    from django_tenants.utils import schema_context

                    with schema_context(organization_schema):
                        source = (
                            cls.all_objects.filter(organization_id=organization.id).order_by("id").first()
                            or cls.all_objects.filter(pk=1).first()
                        )
                        if source:
                            defaults = {
                                field.name: getattr(source, field.attname)
                                for field in cls._meta.concrete_fields
                                if not field.primary_key
                                and field.name not in {"organization", "updated_at"}
                            }
                except Exception:
                    pass

            defaults["organization_id"] = organization.id
            return cls.all_objects.create(**defaults)
        return cls.current()

    @classmethod
    def current(cls):
        organization_id = get_current_organization_id()
        if organization_id:
            from saas.models import Organization

            organization = Organization.objects.filter(pk=organization_id).first()
            if organization:
                return cls.for_organization(organization)
        # Public pages and schemas without an active organization keep the
        # original platform-wide profile for backwards compatibility.
        obj, _ = cls.all_objects.get_or_create(pk=1, defaults={"organization_id": None})
        if obj.organization_id is not None:
            obj.organization_id = None
            obj.save(update_fields=["organization", "updated_at"])
        return obj

    def __str__(self):
        return self.name


class PersonProfile(TenantOwnedModel):
    KIND = [
        ("owner", "مالک"),
        ("manager", "مدیر"),
        ("reception", "پذیرش"),
        ("accountant", "مالی"),
        ("technician", "تعمیرکار"),
        ("courier", "پیک"),
        ("customer", "مشتری"),
        ("colleague", "همکار"),
        ("supplier", "تامین‌کننده"),
        ("other", "سایر"),
    ]
    ACCESS = [
        ("none", "بدون دسترسی"),
        ("operator", "اپراتور"),
        ("finance", "مالی"),
        ("manager", "مدیر"),
        ("admin", "مدیر کل"),
    ]
    name = models.CharField(max_length=120)
    family_name = models.CharField(max_length=120, blank=True)
    kind = models.CharField(max_length=20, choices=KIND, default="other")
    role_title = models.CharField(max_length=120, blank=True)
    national_id = models.CharField(max_length=10, blank=True, validators=[NATIONAL_CODE_VALIDATOR])
    phone = models.CharField(max_length=30, blank=True)
    second_phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    province = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=80, blank=True)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    bank_card = models.CharField(max_length=40, blank=True)
    access_level = models.CharField(max_length=20, choices=ACCESS, default="none")
    is_active = models.BooleanField(default=True)
    needs_review = models.BooleanField(default=False, db_index=True)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["kind", "name", "family_name"]

    @property
    def full_name(self):
        return f"{self.name} {self.family_name}".strip()

    def __str__(self):
        return self.full_name


class RepairIssueCategory(models.Model):
    title = models.CharField(max_length=120, unique=True)
    slug = models.SlugField(max_length=140, unique=True, allow_unicode=True)
    icon = models.CharField(max_length=50, default="wrench")
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "title"]
        verbose_name = "دسته عیب تعمیر"
        verbose_name_plural = "دسته‌های عیب تعمیر"

    def __str__(self):
        return self.title


class RepairIssueOption(models.Model):
    category = models.ForeignKey(RepairIssueCategory, on_delete=models.CASCADE, related_name="options")
    title = models.CharField(max_length=160)
    slug = models.SlugField(max_length=180, allow_unicode=True)
    icon = models.CharField(max_length=50, default="circle-dot")
    description = models.CharField(max_length=240, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["category__sort_order", "sort_order", "title"]
        unique_together = [("category", "title")]
        verbose_name = "عیب قابل انتخاب"
        verbose_name_plural = "عیب‌های قابل انتخاب"

    def __str__(self):
        return f"{self.category.title} - {self.title}"


class OnlineRepairLead(TenantOwnedModel):
    STATUS = [
        ("draft", "پیش‌نویس"),
        ("otp_sent", "کد تایید ارسال شده"),
        ("proposal_open", "منتشر شده برای قیمت‌دهی تعمیرگاه‌ها"),
        ("priced", "دارای پیشنهاد قیمت"),
        ("customer_notified", "اطلاع‌رسانی به مشتری انجام شد"),
        ("matched", "ارتباط با تعمیرگاه تأیید شد"),
        ("converted", "تبدیل به پذیرش شد"),
        ("customer_repaired", "مشتری اعلام کرد تعمیر انجام شده است"),
        ("expired", "منقضی شده"),
    ]
    DELIVERY_METHOD = [
        ("bring_to_shop", "تحویل حضوری به تعمیرگاه"),
        ("courier", "دریافت با پیک از مشتری"),
    ]
    PICKUP_FEE_POLICY = [
        ("customer", "کرایه پیک جداگانه و به عهده مشتری"),
        ("workshop_free", "رایگان برای مشتری؛ هزینه با تعمیرگاه"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    tracking_code = models.CharField(max_length=20, unique=True, db_index=True, default=generate_online_tracking_code, editable=False)
    tracking_notified_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default="draft")
    customer_name = models.CharField(max_length=180)
    phone = models.CharField(max_length=20, db_index=True)
    province = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=80, blank=True)
    address = models.TextField(blank=True)
    device_brand = models.CharField(max_length=100, blank=True)
    device_model = models.CharField(max_length=100, blank=True)
    device_marketing_name = models.CharField(max_length=160, blank=True, default="")
    canonical_model_uuid = models.UUIDField(null=True, blank=True, db_index=True)
    canonical_model_key = models.CharField(max_length=240, blank=True, db_index=True)
    imei = models.CharField(max_length=20, blank=True)
    issue_option_ids = models.JSONField(default=list, blank=True)
    issue_options = models.ManyToManyField(
        RepairIssueOption,
        through="OnlineRepairLeadIssue",
        related_name="online_repair_leads",
        blank=True,
    )
    issues_text = models.TextField(blank=True)
    delivery_method = models.CharField(max_length=30, choices=DELIVERY_METHOD, default="bring_to_shop")
    pickup_fee_policy = models.CharField(max_length=30, choices=PICKUP_FEE_POLICY, default="customer")
    pickup_fee_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    pickup_address = models.TextField(blank=True)
    pickup_address_map = models.TextField(blank=True)
    pickup_address_detail = models.CharField(max_length=260, blank=True)
    pickup_lat = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    pickup_lng = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    pickup_date = models.CharField(max_length=20, blank=True)
    pickup_time = models.CharField(max_length=20, blank=True)
    customer_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="online_repair_leads")
    estimated_min_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    estimated_max_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    estimated_avg_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    estimate_source = models.CharField(max_length=160, blank=True)
    estimate_confidence = models.CharField(max_length=40, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    first_customer_notify_at = models.DateTimeField(null=True, blank=True)
    customer_notified_at = models.DateTimeField(null=True, blank=True)
    selected_offer = models.ForeignKey(
        "OnlineRepairOffer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="currently_selected_for_leads",
    )
    selected_offer_at = models.DateTimeField(null=True, blank=True, db_index=True)
    customer_repaired_at = models.DateTimeField(null=True, blank=True)
    otp_code = models.CharField(max_length=8, blank=True)
    otp_sent_at = models.DateTimeField(null=True, blank=True)
    otp_verified_at = models.DateTimeField(null=True, blank=True)
    verification_attempts = models.PositiveIntegerField(default=0)
    secretary_followup_required = models.BooleanField(default=True)
    created_repair = models.ForeignKey(Repair, on_delete=models.SET_NULL, null=True, blank=True, related_name="online_leads")
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        verbose_name = "سرنخ پذیرش آنلاین"
        verbose_name_plural = "سرنخ‌های پذیرش آنلاین"

    @property
    def customer_first_name(self):
        parts = (self.customer_name or "").strip().split(maxsplit=1)
        return parts[0] if parts else ""

    @property
    def customer_last_name(self):
        parts = (self.customer_name or "").strip().split(maxsplit=1)
        return parts[1] if len(parts) > 1 else ""

    @property
    def is_verified(self):
        return self.otp_verified_at is not None and self.status in {"proposal_open", "priced", "customer_notified", "matched", "converted", "customer_repaired"}

    @property
    def connection(self):
        """The current active contact, preserving older contacts as history."""
        cached = getattr(self, "_active_connections", None)
        if cached is not None:
            return cached[0] if cached else None
        return self.connections.filter(status="active").select_related("workshop", "offer").order_by("-established_at").first()

    @property
    def offer_expires_at(self):
        base = self.published_at or self.created_at
        return base + timedelta(days=3) if base else None

    @property
    def is_offer_window_open(self):
        if self.status not in {"proposal_open", "priced", "customer_notified", "matched"}:
            return False
        expires_at = self.offer_expires_at
        return bool(expires_at and expires_at > timezone.now())

    @property
    def can_change_offer_selection(self):
        if not self.is_offer_window_open:
            return False
        return not self.selected_offer_at or self.selected_offer_at + timedelta(hours=6) <= timezone.now()

    @property
    def selection_remaining_minutes(self):
        if not self.selected_offer_at:
            return 0
        remaining = self.selected_offer_at + timedelta(hours=6) - timezone.now()
        return max(int(remaining.total_seconds() // 60), 0)

    @property
    def selection_remaining_display(self):
        minutes = self.selection_remaining_minutes
        if minutes <= 0:
            return "اکنون امکان تغییر انتخاب دارید"
        hours, mins = divmod(minutes, 60)
        if hours:
            return f"{hours} ساعت و {mins} دقیقه تا امکان تغییر انتخاب"
        return f"{mins} دقیقه تا امکان تغییر انتخاب"

    @property
    def offer_remaining_minutes(self):
        expires_at = self.offer_expires_at
        if not expires_at:
            return 0
        remaining = expires_at - timezone.now()
        return max(int(remaining.total_seconds() // 60), 0)

    @property
    def offer_remaining_display(self):
        minutes = self.offer_remaining_minutes
        if minutes <= 0:
            return "منقضی شده"
        hours, mins = divmod(minutes, 60)
        days, hours = divmod(hours, 24)
        if days:
            return f"{days} روز و {hours} ساعت"
        if hours:
            return f"{hours} ساعت و {mins} دقیقه"
        return f"{mins} دقیقه"

    @property
    def estimate_range_display(self):
        if self.estimated_min_toman and self.estimated_max_toman:
            return f"{int(self.estimated_min_toman):,} تا {int(self.estimated_max_toman):,} تومان"
        if self.estimated_avg_toman:
            return f"حدود {int(self.estimated_avg_toman):,} تومان"
        return "در انتظار قیمت تعمیرگاه‌ها"

    def __str__(self):
        return f"{self.customer_name} - {self.phone}"


class OnlineRepairLeadIssue(models.Model):
    """Relational source of truth replacing issue_option_ids JSON over time."""

    lead = models.ForeignKey(OnlineRepairLead, on_delete=models.CASCADE, related_name="lead_issues")
    issue_option = models.ForeignKey(RepairIssueOption, on_delete=models.PROTECT, related_name="lead_issue_links")
    canonical_issue_uuid = models.UUIDField(null=True, blank=True, db_index=True)
    canonical_issue_key = models.CharField(max_length=240, blank=True, db_index=True)
    title_snapshot = models.CharField(max_length=160)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["lead", "issue_option"], name="repairs_lead_issue_unique"),
        ]
        indexes = [models.Index(fields=["canonical_issue_uuid", "lead"], name="repair_lead_issue_canon")]

    def __str__(self):
        return f"{self.lead_id}: {self.title_snapshot}"


class OnlineRepairOffer(models.Model):
    STATUS = [
        ("submitted", "ارسال شده"),
        ("seen", "دیده شده توسط مشتری"),
        ("accepted", "انتخاب شده توسط مشتری"),
        ("rejected", "رد شده"),
        ("expired", "منقضی شده"),
    ]

    lead = models.ForeignKey(OnlineRepairLead, on_delete=models.CASCADE, related_name="workshop_offers")
    workshop = models.ForeignKey("saas.Organization", on_delete=models.CASCADE, related_name="online_repair_offers")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_online_repair_offers")
    price_min_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    price_max_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    final_price_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    estimated_days = models.PositiveIntegerField(default=0)
    warranty_days = models.PositiveIntegerField(default=0)
    distance_km = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    workshop_city = models.CharField(max_length=80, blank=True)
    workshop_rating = models.DecimalField(max_digits=3, decimal_places=2, default=0)
    rating_count = models.PositiveIntegerField(default=0)
    note = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default="submitted", db_index=True)
    notify_after = models.DateTimeField(null=True, blank=True, db_index=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    customer_sms_requested = models.BooleanField(default=False, db_index=True)
    customer_sms_sent_at = models.DateTimeField(null=True, blank=True)
    customer_sms_message_id = models.CharField(max_length=120, blank=True)
    customer_sms_cost_toman = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    customer_sms_error = models.CharField(max_length=500, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True, db_index=True)
    contact_shared_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["lead", "workshop"], name="unique_online_offer_per_workshop"),
        ]
        verbose_name = "پیشنهاد قیمت تعمیر آنلاین"
        verbose_name_plural = "پیشنهادهای قیمت تعمیر آنلاین"

    @property
    def display_price(self):
        if self.final_price_toman:
            return f"{int(self.final_price_toman):,} تومان"
        if self.price_min_toman and self.price_max_toman:
            return f"{int(self.price_min_toman):,} تا {int(self.price_max_toman):,} تومان"
        return "در انتظار تکمیل قیمت"

    @property
    def warranty_display(self):
        return f"{self.warranty_days} روز گارانتی تعمیر" if self.warranty_days else "بدون گارانتی تعمیر"

    @property
    def proximity_display(self):
        if self.distance_km is not None:
            return f"{self.distance_km} کیلومتر"
        if self.workshop_city and self.lead.city and self.workshop_city == self.lead.city:
            return "همان شهر"
        return self.workshop_city or "فاصله نامشخص"

    @property
    def star_percent(self):
        return min(max(float(self.workshop_rating or 0) / 5 * 100, 0), 100)

    def __str__(self):
        return f"{self.workshop} → {self.lead}"


class OnlineRepairConnection(TenantOwnedModel):
    """Durable marketplace relationship after the customer accepts one offer.

    The marketplace table lives in the controlled shared operational schema,
    while ``organization`` and ``workshop`` identify the selected tenant.  No
    customer contact is disclosed to other workshops.
    """

    STATUS = [
        ("active", "ارتباط فعال"),
        ("closed", "بسته شده"),
    ]

    lead = models.ForeignKey(OnlineRepairLead, on_delete=models.CASCADE, related_name="connections")
    offer = models.ForeignKey(OnlineRepairOffer, on_delete=models.PROTECT, related_name="connections")
    workshop = models.ForeignKey("saas.Organization", on_delete=models.PROTECT, related_name="online_repair_connections")
    customer_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="online_repair_connections",
    )
    customer_name = models.CharField(max_length=180)
    customer_phone = models.CharField(max_length=20, db_index=True)
    status = models.CharField(max_length=20, choices=STATUS, default="active", db_index=True)
    established_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-established_at"]
        indexes = [models.Index(fields=["workshop", "status", "established_at"])]
        constraints = [
            models.UniqueConstraint(
                fields=["lead"],
                condition=models.Q(status="active"),
                name="unique_active_online_repair_connection",
            ),
        ]
        verbose_name = "ارتباط درخواست آنلاین با تعمیرگاه"
        verbose_name_plural = "ارتباط‌های درخواست آنلاین با تعمیرگاه"

    def __str__(self):
        return f"{self.customer_name} → {self.workshop}"


class AuctionItem(TenantOwnedModel):
    SALE_PURPOSE = [("for_use", "فروش برای استفاده"), ("for_parts", "فروش برای قطعات")]
    SOURCE_TYPE = [
        ("device", "دستگاه"),
        ("part", "قطعه"),
        ("accessory", "لوازم جانبی"),
        ("other", "سایر"),
    ]
    STATUS = [
        ("draft", "پیش‌نویس"),
        ("open", "فعال"),
        ("closed", "بسته شده"),
        ("sold", "فروخته شده"),
        ("cancelled", "لغو شده"),
    ]
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    repair = models.ForeignKey(Repair, on_delete=models.SET_NULL, null=True, blank=True, related_name="auctions")
    sale_purpose = models.CharField(max_length=20, choices=SALE_PURPOSE, default="for_use", db_index=True)
    source_type = models.CharField(max_length=20, choices=SOURCE_TYPE, default="device")
    title = models.CharField(max_length=180)
    base_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    min_increment = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    current_bid = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    bidder_name = models.CharField(max_length=160, blank=True)
    bidder_phone = models.CharField(max_length=30, blank=True)
    winner_name = models.CharField(max_length=160, blank=True)
    winner_phone = models.CharField(max_length=30, blank=True)
    settlement_note = models.CharField(max_length=260, blank=True)
    start_date = models.CharField(max_length=20, blank=True)
    end_date = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default="draft")
    description = models.TextField(blank=True)
    seller_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="auction_items_for_sale")
    seller_phone = models.CharField(max_length=30, blank=True, db_index=True)
    seller_identity_hash = models.CharField(max_length=64, blank=True, db_index=True)
    seller_province = models.CharField(max_length=80, blank=True, db_index=True)
    seller_city = models.CharField(max_length=80, blank=True, db_index=True)
    view_count = models.PositiveIntegerField(default=0, db_index=True)
    published_at = models.DateTimeField(null=True, blank=True, db_index=True)
    ended_at = models.DateTimeField(null=True, blank=True, db_index=True)
    imei = models.CharField(max_length=20, blank=True, db_index=True)
    imei_verified = models.BooleanField(default=False, db_index=True)
    imei_source = models.CharField(max_length=30, blank=True)
    seller_otp_verified_at = models.DateTimeField(null=True, blank=True)
    sale_bundle = models.BooleanField(default=True)
    bundle_contents = models.JSONField(default=list, blank=True)
    device_brand = models.CharField(max_length=100, blank=True)
    device_model = models.CharField(max_length=120, blank=True)
    defect_summary = models.TextField(blank=True)
    healthy_parts = models.JSONField(default=list, blank=True)
    seller_expected_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    workshop_valuation = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    source_flow = models.CharField(max_length=30, choices=[("workshop_failed_repair","تعمیر ناموفق"),("public_seller","فروشنده عمومی"),("workshop_direct","ثبت مستقیم تعمیرگاه")], default="workshop_direct", db_index=True)
    ownership_confirmed = models.BooleanField(default=False)
    hamta_transfer_confirmed = models.BooleanField(default=False)
    theft_checked_at = models.DateTimeField(null=True, blank=True)
    theft_check_clear = models.BooleanField(default=False)
    terms_accepted_at = models.DateTimeField(null=True, blank=True)
    submitted_for_review_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_auction_items")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)
    device_condition = models.CharField(max_length=20, choices=[("new", "نو"), ("used", "دست دوم")], default="used")
    power_status = models.CharField(max_length=20, choices=[("on", "روشن"), ("off", "خاموش")], default="on")
    color = models.CharField(max_length=40, blank=True)
    storage_capacity = models.CharField(max_length=30, blank=True)
    ram_capacity = models.CharField(max_length=30, blank=True)
    battery_health = models.PositiveSmallIntegerField(null=True, blank=True)
    screen_status = models.CharField(max_length=40, blank=True)
    lock_status = models.CharField(max_length=30, blank=True)
    offline_condition = models.CharField(max_length=30, choices=[("needs_repair", "نیاز به تعمیر"), ("not_repairable", "قابل تعمیر نیست")], blank=True)
    issue_type = models.CharField(max_length=80, blank=True)
    required_parts = models.CharField(max_length=260, blank=True)
    issue_description = models.TextField(blank=True)
    unrepaired_defect = models.CharField(max_length=260, blank=True)
    expert_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    expert_price_source = models.CharField(
        max_length=20,
        choices=[("none", "بدون قیمت کارشناسی"), ("workshop", "میانگین تعمیرگاه‌ها"), ("superadmin", "قیمت رسمی سوپرادمین")],
        default="none",
        db_index=True,
    )
    expert_price_set_by_label = models.CharField(max_length=180, blank=True)
    expert_price_set_at = models.DateTimeField(null=True, blank=True)
    valuation_status = models.CharField(max_length=20, choices=[("pending", "در انتظار ارجاع"), ("assigned", "ارجاع‌شده"), ("valued", "کارشناسی‌شده"), ("unavailable", "بدون تعمیرگاه")], default="pending", db_index=True)
    valuation_count = models.PositiveSmallIntegerField(default=0)
    valuation_low = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valuation_high = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valuation_average = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    warranty_status = models.CharField(max_length=20, choices=[("has", "دارد"), ("none", "ندارد"), ("expired", "منقضی شده")], default="none")
    sim_count = models.CharField(max_length=20, choices=[("single", "تک سیم"), ("dual", "دو سیم")], default="dual")
    box_contents = models.JSONField(default=list, blank=True)
    starts_at = models.DateTimeField(null=True, blank=True, db_index=True)
    ends_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["seller_identity_hash", "created_at"], name="auction_seller_month_idx")]

    @property
    def minimum_public_bid(self):
        from decimal import Decimal
        base = self.current_bid or self.base_price or Decimal("0")
        if self.current_bid and self.min_increment:
            return base + self.min_increment
        if self.current_bid:
            return base + Decimal("1")
        return self.base_price or self.min_increment or Decimal("1")

    @property
    def public_bid_count(self):
        try:
            return self.bids.count()
        except Exception:
            return 0

    def __str__(self):
        return self.title


class AuctionImage(TenantOwnedModel):
    IMAGE_TYPES = [("imei_screen", "نمایش IMEI با کد *#06#"), ("phone_with_box", "گوشی همراه جعبه"), ("box_imei", "برچسب IMEI جعبه")]

    auction = models.ForeignKey(AuctionItem, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="auctions/items/%Y/%m/")
    image_type = models.CharField(max_length=30, choices=IMAGE_TYPES, blank=True, db_index=True)
    caption = models.CharField(max_length=160, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "id"]
        constraints = [
            models.UniqueConstraint(fields=["auction", "sort_order"], name="auction_image_unique_sort"),
            models.UniqueConstraint(fields=["auction", "image_type"], condition=models.Q(image_type__gt=""), name="auction_image_unique_type"),
        ]
        verbose_name = "تصویر مزایده"
        verbose_name_plural = "تصاویر مزایده"

    def __str__(self):
        return f"{self.auction_id} - {self.sort_order}"


class AuctionBid(TenantOwnedModel):
    auction = models.ForeignKey(AuctionItem, on_delete=models.CASCADE, related_name="bids")
    bidder_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="auction_bids")
    bidder_name = models.CharField(max_length=160)
    bidder_phone = models.CharField(max_length=30)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    note = models.CharField(max_length=260, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=260, blank=True)
    is_accepted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-amount", "-created_at"]
        indexes = [
            models.Index(fields=["auction", "-amount"]),
            models.Index(fields=["bidder_phone", "-created_at"]),
        ]
        verbose_name = "پیشنهاد مزایده"
        verbose_name_plural = "پیشنهادهای مزایده"

    def __str__(self):
        return f"{self.auction} - {self.amount}"



class AuctionView(TenantOwnedModel):
    auction = models.ForeignKey(AuctionItem, on_delete=models.CASCADE, related_name="views")
    viewer_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="auction_views")
    fingerprint_hash = models.CharField(max_length=64, db_index=True)
    province = models.CharField(max_length=80, blank=True, db_index=True)
    city = models.CharField(max_length=80, blank=True, db_index=True)
    viewed_on = models.DateField(default=timezone.localdate, db_index=True)
    viewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-viewed_at"]
        constraints = [
            models.UniqueConstraint(fields=["auction", "fingerprint_hash", "viewed_on"], name="unique_auction_view_per_day"),
        ]
        indexes = [
            models.Index(fields=["auction", "viewed_at"]),
            models.Index(fields=["province", "city", "viewed_at"]),
        ]
        verbose_name = "بازدید مزایده"
        verbose_name_plural = "بازدیدهای مزایده"


class AuctionBuyerInquiry(TenantOwnedModel):
    STATUS = [
        ("pending", "در انتظار پاسخ فروشنده"),
        ("approved", "ارتباط تأیید شد"),
        ("rejected", "رد شد"),
        ("closed", "بسته شد"),
    ]
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    auction = models.ForeignKey(AuctionItem, on_delete=models.CASCADE, related_name="buyer_inquiries")
    buyer_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="auction_inquiries")
    buyer_name = models.CharField(max_length=160)
    buyer_phone = models.CharField(max_length=20)
    message = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default="pending", db_index=True)
    seller_response = models.CharField(max_length=500, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["auction", "buyer_user"], condition=models.Q(status__in=["pending", "approved"]), name="one_open_auction_inquiry_per_buyer"),
        ]
        indexes = [models.Index(fields=["auction", "status", "created_at"])]
        verbose_name = "درخواست ارتباط خریدار مزایده"
        verbose_name_plural = "درخواست‌های ارتباط خریداران مزایده"


class AuctionPartMatch(TenantOwnedModel):
    STATUS = [("new", "جدید"), ("quoted", "قیمت اعلام شد"), ("dismissed", "رد شد")]
    auction = models.ForeignKey(AuctionItem, on_delete=models.CASCADE, related_name="part_matches")
    part_request = models.ForeignKey("PartRequest", on_delete=models.CASCADE, related_name="auction_matches")
    organization = models.ForeignKey("saas.Organization", on_delete=models.CASCADE, related_name="auction_part_matches")
    matched_text = models.CharField(max_length=220, blank=True)
    quoted_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    status = models.CharField(max_length=20, choices=STATUS, default="new", db_index=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["auction", "part_request"], name="unique_auction_part_match")]
        ordering = ["-created_at"]




class OtpChallenge(models.Model):
    PURPOSE = [
        ("register", "ثبت‌نام"),
        ("password_reset", "بازیابی رمز عبور"),
        ("theft_report", "تأیید گزارش سرقت"),
        ("delivery_proxy", "تأیید تحویل به مراجعه‌کننده"),
        ("auction_seller", "تأیید فروشنده مزایده"),
    ]

    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    phone = models.CharField(max_length=20, db_index=True)
    purpose = models.CharField(max_length=30, choices=PURPOSE, db_index=True)
    code_hash = models.CharField(max_length=255)
    context_data = models.JSONField(default=dict, blank=True)
    expires_at = models.DateTimeField(db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    provider_message_id = models.CharField(max_length=140, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=260, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["phone", "purpose", "-created_at"]),
            models.Index(fields=["ip_address", "-created_at"]),
        ]
        verbose_name = "کد تایید یکبار مصرف"
        verbose_name_plural = "کدهای تایید یکبار مصرف"

    @property
    def is_usable(self):
        return bool(
            self.verified_at
            and not self.consumed_at
            and self.expires_at > timezone.now()
            and self.attempts <= 5
        )

    def __str__(self):
        return f"{self.get_purpose_display()} - {self.phone}"


class PublicRegistrationRequest(models.Model):
    USER_TYPE = [
        ("individual", "کاربر عادی"),
        ("workshop", "تعمیرگاه"),
        ("technician", "تعمیرکار"),
        ("supplier", "تأمین‌کننده قطعه"),
        ("warranty_company", "شرکت‌ها"),
        ("courier", "پیک موتوری"),
    ]
    STATUS = [
        ("pending", "در انتظار بررسی"),
        ("approved", "تایید شده"),
        ("rejected", "رد شده"),
    ]
    GENDER = [
        ("male", "مرد"),
        ("female", "زن"),
    ]

    user = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="public_registration_requests")
    user_type = models.CharField(max_length=20, choices=USER_TYPE, default="individual")
    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=100)
    gender = models.CharField(max_length=20, choices=GENDER, default="male")
    national_code = models.CharField(max_length=10, validators=[NATIONAL_CODE_VALIDATOR])
    phone = models.CharField(max_length=20, db_index=True)
    email = models.EmailField(blank=True)
    province = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=80, blank=True)
    telegram_id = models.CharField(max_length=80, blank=True)
    workshop_name = models.CharField(max_length=180, blank=True)
    has_license = models.BooleanField(default=False)
    license_image = models.ImageField(upload_to="registrations/licenses/", blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS, default="pending")
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["phone", "-created_at"], name="repairs_pub_phone_1feefd_idx"),
            models.Index(fields=["status", "-created_at"], name="repairs_pub_status_c47ebb_idx"),
        ]
        verbose_name = "درخواست ثبت‌نام عمومی"
        verbose_name_plural = "درخواست‌های ثبت‌نام عمومی"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def __str__(self):
        return f"{self.full_name} - {self.phone}"


# Import audit models live in a focused module so this already-large domain
# model file does not grow further.  Importing them here keeps Django's normal
# model discovery and migration state intact.
from .legacy_import_models import LegacyImportMapping, LegacyImportReview, LegacyImportRun  # noqa: E402,F401
