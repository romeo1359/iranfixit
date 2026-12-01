from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from saas.models import TenantOwnedModel


NATIONAL_CODE_VALIDATOR = RegexValidator(r"^\d{10}$", "کد ملی باید دقیقاً ۱۰ رقم عددی باشد.")


class Customer(TenantOwnedModel):
    GENDER_CHOICES = [
        ("male", "آقا"),
        ("female", "خانم"),
        ("company", "شرکت"),
    ]
    STATUS_CHOICES = [
        ("active", "فعال"),
        ("vip", "ویژه"),
        ("blocked", "مسدود"),
        ("inactive", "غیرفعال"),
    ]
    SOURCE_CHOICES = [
        ("walkin", "مراجعه حضوری"),
        ("online", "درخواست آنلاین"),
        ("referral", "معرفی‌شده"),
        ("colleague", "همکار"),
        ("instagram", "اینستاگرام"),
        ("other", "سایر"),
    ]

    name = models.CharField(max_length=200)
    phone = models.CharField(max_length=20)
    gender = models.CharField(max_length=20, choices=GENDER_CHOICES, default="male")
    is_colleague = models.BooleanField(default=False)
    external_organization_id = models.PositiveBigIntegerField(null=True, blank=True, db_index=True)
    shop_name = models.CharField(max_length=200, blank=True)
    landline = models.CharField(max_length=30, blank=True)
    second_phone = models.CharField(max_length=30, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    address = models.TextField(blank=True)
    map_address = models.CharField(max_length=500, blank=True)
    province = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=80, blank=True)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)

    # Advanced CRM fields
    national_id = models.CharField(max_length=10, blank=True, validators=[NATIONAL_CODE_VALIDATOR])
    email = models.EmailField(blank=True)
    birth_date = models.CharField(max_length=20, blank=True, help_text="تاریخ شمسی مثل ۱۴۰۳/۰۱/۰۱")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default="walkin")
    tags = models.CharField(max_length=240, blank=True, help_text="برچسب‌ها را با ویرگول جدا کنید.")
    credit_limit = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    credit_score = models.PositiveSmallIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        help_text="امتیاز اعتبار داخلی از ۱ تا ۱۰",
    )
    debt_reminder_enabled = models.BooleanField(default=True)
    debt_reminder_interval_days = models.PositiveSmallIntegerField(
        default=7,
        validators=[MinValueValidator(2), MaxValueValidator(90)],
    )
    note = models.TextField(blank=True)
    needs_review = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "phone"]
        verbose_name = "مشتری"
        verbose_name_plural = "مشتریان"
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "external_organization_id"],
                condition=models.Q(external_organization_id__isnull=False),
                name="customers_org_external_org_unique",
            ),
            models.UniqueConstraint(
                fields=["organization", "phone"],
                condition=~models.Q(phone=""),
                name="customers_org_phone_present_unique",
            )
        ]
        indexes = [
            models.Index(fields=["organization", "name"], name="cust_org_name_idx"),
            models.Index(fields=["organization", "status"], name="cust_org_status_idx"),
            models.Index(fields=["organization", "updated_at"], name="cust_org_updated_idx"),
        ]

    @property
    def display_name(self):
        if self.shop_name:
            return f"{self.name} - {self.shop_name}"
        return self.name

    @property
    def tag_list(self):
        return [x.strip() for x in (self.tags or "").replace("،", ",").split(",") if x.strip()]

    def __str__(self):
        return self.display_name
