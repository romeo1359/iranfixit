import secrets
from django.conf import settings
from django.db import models
from django.db.utils import OperationalError, ProgrammingError
from customers.models import Customer
from saas.models import TenantOwnedModel
from .imei import normalize_imei_for_storage


class TacDeviceIdentity(models.Model):
    SOURCE_CHOICES = [
        ("external", "تأییدشده API"),
        ("history", "سوابق پذیرش"),
        ("manual", "تأیید دستی سوپرادمین"),
        ("catalog", "کاتالوگ داخلی"),
        ("pending_review", "در انتظار تأیید سوپرادمین"),
    ]

    tac = models.CharField(max_length=8, unique=True, db_index=True)
    sample_imei = models.CharField(max_length=15, blank=True, default="", db_index=True)
    brand = models.CharField(max_length=100)
    technical_model = models.CharField(max_length=160, blank=True)
    marketing_name = models.CharField(max_length=160, blank=True, help_text="عنوان مدل در مخزن")
    image = models.ImageField(upload_to="catalog/device-models/", blank=True, null=True)
    internal_note = models.TextField(blank=True)
    sort_order = models.PositiveIntegerField(default=0, db_index=True)
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default="history")
    lookup_count = models.PositiveIntegerField(default=0)
    last_seen_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "brand", "marketing_name", "technical_model", "-last_seen_at"]
        verbose_name = "شناسه TAC دستگاه"
        verbose_name_plural = "شناسه‌های TAC دستگاه"

    def __str__(self):
        return f"{self.tac} - {self.brand} {self.marketing_name or self.technical_model}"

    @classmethod
    def remember(cls, tac, brand, technical_model="", marketing_name="", source="history", sample_imei=""):
        raw_digits = "".join(ch for ch in str(sample_imei or tac or "") if ch.isdigit())
        tac = "".join(ch for ch in str(tac or raw_digits or "") if ch.isdigit())[:8]
        sample_imei = raw_digits[:15] if len(raw_digits) >= 15 else ""
        # Provider payloads and scanner metadata are untrusted in length.  Keep
        # the cache write inside the actual database limits so reception never
        # succeeds and then emits a varchar(160) persistence error.
        brand = " ".join(str(brand or "").split())[:100]
        technical_model = " ".join(str(technical_model or "").split())[:160]
        marketing_name = " ".join(str(marketing_name or "").split())[:160]
        if len(tac) != 8 or not (brand or technical_model or marketing_name):
            return None
        try:
            source = source if source in dict(cls.SOURCE_CHOICES) else "history"
            priority = {"pending_review": 0, "history": 1, "catalog": 2, "manual": 3, "external": 4}
            obj = cls.objects.filter(tac=tac).first()
            if obj:
                # A repair history observation must never downgrade a model that
                # was confirmed by API, superadmin, or the approved catalog.
                can_replace_identity = priority.get(source, 0) >= priority.get(obj.source, 0)
                updates = {"lookup_count": models.F("lookup_count") + 1}
                if sample_imei and not obj.sample_imei:
                    updates["sample_imei"] = sample_imei
                if can_replace_identity:
                    if brand:
                        updates["brand"] = brand
                    if technical_model:
                        updates["technical_model"] = technical_model
                    if marketing_name:
                        updates["marketing_name"] = marketing_name
                    updates["source"] = source
                cls.objects.filter(pk=obj.pk).update(**updates)
                obj.refresh_from_db()
                return obj
            identity_template = cls.objects.filter(brand__iexact=brand)
            if marketing_name:
                identity_template = identity_template.filter(marketing_name__iexact=marketing_name)
            elif technical_model:
                identity_template = identity_template.filter(technical_model__iexact=technical_model)
            identity_template = identity_template.order_by("-last_seen_at").first()
            obj = cls.objects.create(
                tac=tac,
                brand=brand,
                technical_model=technical_model,
                marketing_name=marketing_name,
                source=source,
                sample_imei=sample_imei,
                lookup_count=1,
                image=identity_template.image if identity_template else None,
                internal_note=identity_template.internal_note if identity_template else "",
                sort_order=identity_template.sort_order if identity_template else 0,
            )
            return obj
        except (OperationalError, ProgrammingError):
            # During first deployment the new cache table may not exist until migrate finishes.
            return None


class Device(TenantOwnedModel):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE)
    device_type = models.CharField(max_length=80, blank=True, default="", db_index=True)
    brand = models.CharField(max_length=100)
    model = models.CharField(max_length=100)
    imei = models.CharField(max_length=50, null=True, blank=True)
    serial_number = models.CharField(max_length=120, blank=True, default="", db_index=True)
    tac = models.CharField(max_length=8, blank=True, default="", db_index=True)
    technical_model = models.CharField(max_length=160, blank=True, default="")
    marketing_name = models.CharField(max_length=160, blank=True, default="")
    # Public-catalog reference by value, deliberately not a cross-schema FK.
    canonical_model_uuid = models.UUIDField(null=True, blank=True, db_index=True)
    canonical_model_key = models.CharField(max_length=240, blank=True, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["organization", "imei"], name="device_org_imei_idx"),
            models.Index(fields=["organization", "serial_number"], name="device_org_serial_idx"),
            models.Index(fields=["customer", "brand"], name="device_cust_brand_idx"),
        ]

    def save(self, *args, **kwargs):
        if not self.organization_id and self.customer_id:
            self.organization_id = getattr(self.customer, "organization_id", None)
        # IMEI providers can return labels far beyond the database limits.
        # Truncate defensively so a malformed lookup cannot abort reception.
        for field_name in ("device_type", "brand", "model", "technical_model", "marketing_name"):
            field = self._meta.get_field(field_name)
            value = " ".join(str(getattr(self, field_name, "") or "").split())
            setattr(self, field_name, value[: field.max_length])
        self.serial_number = " ".join(str(self.serial_number or "").split())[:120]
        original_imei = self.imei
        self.imei = normalize_imei_for_storage(self.imei)
        imei_digits = "".join(ch for ch in str(self.imei or "") if ch.isdigit())
        if not self.imei:
            self.tac = ""
        elif imei_digits and not self.tac and len(imei_digits) >= 8:
            self.tac = imei_digits[:8]
        if not self.technical_model:
            self.technical_model = self.model or ""
        if not self.marketing_name:
            self.marketing_name = self.model or ""
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and original_imei != self.imei:
            kwargs["update_fields"] = set(update_fields) | {"imei", "tac"}
        super().save(*args, **kwargs)
        if self.tac and self.tac != "00000000":
            TacDeviceIdentity.remember(
                self.tac,
                self.brand,
                self.technical_model or self.model,
                self.marketing_name or self.model,
                source="history",
                sample_imei=imei_digits if len(imei_digits) >= 15 else "",
            )

    @property
    def service_identifier(self):
        return self.serial_number or self.imei or ""

    @property
    def service_identifier_label(self):
        return "SN" if self.serial_number else "IMEI"

    def __str__(self):
        return f"{self.brand} {self.marketing_name or self.model}"


class ImeiReport(models.Model):
    THEFT = "theft"
    COMPLAINT = "complaint"
    REPORT_TYPES = [
        (THEFT, "سرقت"),
        (COMPLAINT, "شکایت"),
    ]

    imei = models.CharField(max_length=15, db_index=True)
    report_type = models.CharField(max_length=20, choices=REPORT_TYPES)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    reporter_name = models.CharField(max_length=160, blank=True)
    reporter_phone = models.CharField(max_length=20, blank=True, db_index=True)
    reward_amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    workshop_contact_visible = models.BooleanField(
        default=False,
        db_index=True,
        help_text="فقط با رضایت مالک، نام و شماره تماس او در هشدار تعمیرگاه نمایش داده می‌شود.",
    )
    national_code = models.CharField(max_length=10, blank=True, db_index=True)
    device_brand = models.CharField(max_length=100, blank=True)
    device_model = models.CharField(max_length=180, blank=True)
    lookup_source = models.CharField(max_length=40, blank=True)
    is_device_verified = models.BooleanField(default=False, db_index=True)
    location_address = models.TextField(blank=True)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    otp_verified_at = models.DateTimeField(null=True, blank=True)
    police_tracking_code = models.CharField(max_length=80, blank=True, db_index=True)
    tracking_code = models.CharField(max_length=24, unique=True, blank=True, db_index=True)
    incident_at = models.CharField(max_length=40, blank=True)
    incident_kind = models.CharField(max_length=20, choices=[("stolen", "سرقت شده"), ("lost", "مفقود شده")], default="stolen")
    police_reported = models.BooleanField(default=False)
    valid_until = models.DateTimeField(null=True, blank=True, db_index=True)
    last_renewed_at = models.DateTimeField(null=True, blank=True)
    renewal_reminder_sent_at = models.DateTimeField(null=True, blank=True)
    terms_version = models.CharField(max_length=30, blank=True)
    terms_accepted_at = models.DateTimeField(null=True, blank=True)
    consent_ip = models.GenericIPAddressField(null=True, blank=True)
    approval_status = models.CharField(max_length=20, choices=[("pending", "در انتظار تأیید"), ("approved", "تأیید شده"), ("rejected", "رد شده")], default="approved", db_index=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="approved_imei_reports")
    approved_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["imei", "is_active"]),
            models.Index(fields=["reporter_phone", "national_code"]),
        ]

    @property
    def device_label(self):
        return " ".join(x for x in [self.device_brand, self.device_model] if x).strip() or "مدل تأیید نشده"

    @property
    def location_label(self):
        if self.location_address:
            return self.location_address
        if self.latitude is not None and self.longitude is not None:
            return "موقعیت روی نقشه ثبت شده است"
        return "-"

    @property
    def has_valid_alert(self):
        return bool(
            self.is_active
            and self.approval_status == "approved"
            and (self.valid_until is None or self.valid_until > timezone.now())
        )

    @classmethod
    def make_tracking_code(cls):
        while True:
            code = secrets.token_urlsafe(9).replace("-", "").replace("_", "")[:12].upper()
            if not cls.objects.filter(tracking_code=code).exists():
                return code

    def save(self, *args, **kwargs):
        if not self.tracking_code:
            self.tracking_code = self.make_tracking_code()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.get_report_type_display()} - {self.imei}"


class ImeiTheftSighting(models.Model):
    STATUS_CHOICES = [("open", "جدید"), ("reviewed", "بررسی‌شده"), ("closed", "بسته‌شده")]
    SOURCE_CHOICES = [("acceptance_popup", "هشدار پذیرش"), ("manual", "گزارش دستی")]

    report = models.ForeignKey(ImeiReport, on_delete=models.SET_NULL, null=True, blank=True, related_name="sightings")
    imei = models.CharField(max_length=15, db_index=True)
    source = models.CharField(max_length=30, choices=SOURCE_CHOICES, default="acceptance_popup")
    note = models.TextField(blank=True)
    repair_code = models.CharField(max_length=20, blank=True, db_index=True)
    operator_user_id = models.PositiveBigIntegerField(null=True, blank=True, db_index=True)
    operator_name = models.CharField(max_length=180, blank=True)
    finder_phone = models.CharField(max_length=20, blank=True, db_index=True)
    location_address = models.TextField(blank=True)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="open", db_index=True)
    review_note = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"], name="device_sighting_status"),
            models.Index(fields=["imei", "created_at"], name="device_sighting_imei"),
        ]
        verbose_name = "مشاهده گوشی سرقتی"
        verbose_name_plural = "گزارش‌های مشاهده گوشی سرقتی"

    def __str__(self):
        return f"{self.imei} - {self.get_status_display()}"
