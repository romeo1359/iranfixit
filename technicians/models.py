from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from saas.models import TenantOwnedModel


NATIONAL_CODE_VALIDATOR = RegexValidator(r"^\d{10}$", "کد ملی باید دقیقاً ۱۰ رقم عددی باشد.")


class Technician(TenantOwnedModel):
    STATUS_CHOICES = [
        ("active", "فعال"),
        ("inactive", "غیرفعال"),
        ("suspended", "تعلیق‌شده"),
    ]
    EMPLOYMENT_TYPE_CHOICES = [
        ("owner", "مالک و تعمیرکار اصلی"),
        ("inhouse", "داخلی"),
        ("freelance", "همکار پروژه‌ای"),
        ("contractor", "طرف قرارداد"),
    ]
    SETTLEMENT_METHOD_CHOICES = [
        ("per_case", "اجرت موردی روی هر کار"),
        ("percent", "درصد از اجرت خدمات"),
        ("fixed_salary", "حقوق ثابت ماهانه"),
        ("mixed", "حقوق ثابت + کارانه/درصد"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="technician_workshop_profiles",
        help_text="حساب تعمیرکار ثبت‌نام‌شده در سامانه؛ یک تعمیرکار می‌تواند در چند تعمیرگاه عضو باشد.",
    )
    name = models.CharField(max_length=200)
    username = models.CharField(max_length=150, blank=True, db_index=True)
    skills = models.CharField(max_length=240, blank=True)
    profile_image = models.ImageField(upload_to="technicians/profiles/%Y/%m/", blank=True, null=True)
    phone = models.CharField(max_length=30, blank=True)
    second_phone = models.CharField(max_length=30, blank=True)
    national_id = models.CharField(max_length=10, blank=True, validators=[NATIONAL_CODE_VALIDATOR])
    email = models.EmailField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    employment_type = models.CharField(max_length=20, choices=EMPLOYMENT_TYPE_CHOICES, default="inhouse")
    settlement_method = models.CharField(max_length=20, choices=SETTLEMENT_METHOD_CHOICES, default="per_case")
    commission_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    default_fee = models.DecimalField(max_digits=14, decimal_places=2, default=0, help_text="اجرت پیش‌فرض برای روش موردی")
    monthly_salary = models.DecimalField(max_digits=14, decimal_places=2, default=0, help_text="حقوق ثابت ماهانه برای روش ثابت یا ترکیبی")
    bank_card = models.CharField(max_length=40, blank=True)
    address = models.TextField(blank=True)
    province = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=80, blank=True)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    settlement_note = models.TextField(blank=True, help_text="قواعد اختصاصی تسویه با این تعمیرکار")
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["status", "name"]
        constraints = [
            models.UniqueConstraint(fields=["organization", "user"], condition=models.Q(user__isnull=False), name="technicians_unique_org_user"),
        ]
        verbose_name = "تعمیرکار"
        verbose_name_plural = "تعمیرکارها"

    @property
    def is_active(self):
        return self.status == "active"

    def save(self, *args, **kwargs):
        if self.user_id and not self.username:
            self.username = self.user.username
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name
