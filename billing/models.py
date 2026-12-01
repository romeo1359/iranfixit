import uuid
from decimal import Decimal
import ipaddress
from datetime import date
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, models, transaction
from django.db.models import Q
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.utils import timezone
from repairs.models import Repair
from saas.models import TenantOwnedModel
from .date_utils import parse_accounting_date

NATIONAL_CODE_VALIDATOR = RegexValidator(r"^\d{10}$", "کد ملی باید دقیقاً ۱۰ رقم عددی باشد.")


def generate_inventory_invoice_number():
    return f"IF-{timezone.now():%y%m%d}-{uuid.uuid4().hex[:8].upper()}"

class Invoice(TenantOwnedModel):
    repair = models.OneToOneField(Repair, on_delete=models.CASCADE)
    # Imported archives and high-volume workshops can legitimately exceed the
    # old 8-digit toman ceiling. Keeping every monetary column at the same
    # precision also prevents SQLite's Decimal converter from failing before
    # application-level validation gets a chance to run.
    total_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    deposit_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    paid_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    credit_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    is_paid = models.BooleanField(default=False)
    paid_at = models.DateTimeField(null=True, blank=True)
    deposit_transaction = models.OneToOneField(
        "FinancialTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="intake_deposit_invoice",
        help_text="سند دریافت واقعی بیعانه پذیرش؛ برای داده‌های قدیمی ممکن است خالی باشد.",
    )

    class Meta:
        indexes = [
            models.Index(fields=["organization", "is_paid", "id"], name="invoice_org_paid_id_idx"),
        ]

    def save(self, *args, **kwargs):
        skip_sync = kwargs.pop("_skip_derived_sync", False)
        if not self.organization_id and self.repair_id:
            self.organization_id = getattr(self.repair, "organization_id", None)
        update_fields = kwargs.get("update_fields")
        monetary_fields = {"total_cost", "discount_amount", "deposit_amount", "paid_amount", "is_paid"}
        if update_fields is None or monetary_fields.intersection(update_fields):
            current_due = (
                (self.total_cost or 0)
                - (self.discount_amount or 0)
                - (self.deposit_amount or 0)
                - (self.paid_amount or 0)
            )
            self.credit_amount = 0 if self.is_paid else max(current_due, 0)
            if update_fields is not None:
                kwargs["update_fields"] = set(update_fields) | {"credit_amount"}
        with transaction.atomic():
            previous_amount = 0
            previous_phone = ""
            if self.pk and not skip_sync:
                previous = type(self).all_objects.select_for_update().select_related(
                    "repair__device__customer"
                ).filter(pk=self.pk).first()
                if previous:
                    from .services.balances import invoice_open_amount
                    previous_amount = invoice_open_amount(previous)
                    previous_phone = previous.repair.device.customer.phone
            super().save(*args, **kwargs)
            if not skip_sync:
                from .services.balances import sync_invoice_balance
                sync_invoice_balance(self, previous_amount, previous_phone)

    def __str__(self):
        return f"Invoice {self.id}"


class IranianBank(models.Model):
    name = models.CharField(max_length=120, unique=True)
    code = models.CharField(max_length=10, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "بانک ایران"
        verbose_name_plural = "بانک‌های ایران"

    def __str__(self):
        return self.name


class BankAccount(TenantOwnedModel):
    bank_ref = models.ForeignKey(IranianBank, on_delete=models.SET_NULL, null=True, blank=True, related_name="accounts")
    name = models.CharField(max_length=120)
    account_number = models.CharField(max_length=80, blank=True)
    card_number = models.CharField(max_length=40, blank=True)
    opening_balance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    current_balance = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    balance_updated_at = models.DateTimeField(null=True, blank=True)
    balance_last_transaction_id = models.BigIntegerField(null=True, blank=True)
    balance_is_initialized = models.BooleanField(default=False, db_index=True)
    is_sms_default = models.BooleanField(default=False, db_index=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization"],
                condition=models.Q(is_sms_default=True),
                name="billing_org_sms_default_bank_unique",
            ),
        ]

    def save(self, *args, **kwargs):
        creating = self.pk is None
        if self.opening_balance is None or Decimal(self.opening_balance or 0) < 0:
            raise ValidationError({"opening_balance": "موجودی افتتاحیه صندوق فیزیکی نمی‌تواند منفی باشد."})
        if self.is_sms_default:
            card_number = "".join(char for char in (self.card_number or "") if char.isdigit())
            if not self.is_active or len(card_number) != 16:
                raise ValidationError({"is_sms_default": "برای انتخاب حساب پیش‌فرض پیامک، حساب باید فعال و دارای شماره کارت ۱۶ رقمی باشد."})
            if self.organization_id:
                type(self).all_objects.filter(
                    organization_id=self.organization_id,
                    is_sms_default=True,
                ).exclude(pk=self.pk).update(is_sms_default=False)
        old_opening = None if creating else type(self).all_objects.filter(pk=self.pk).values_list("opening_balance", flat=True).first()
        super().save(*args, **kwargs)
        from .services.balances import rebuild_balance_object
        if creating or not self.balance_is_initialized:
            rebuild_balance_object(self, write=True)
        elif old_opening is not None and old_opening != self.opening_balance:
            type(self).all_objects.filter(pk=self.pk).update(
                current_balance=models.F("current_balance") + (self.opening_balance - old_opening),
                balance_updated_at=timezone.now(),
            )

    def __str__(self):
        return self.name


class CashBox(TenantOwnedModel):
    title = models.CharField(max_length=120)
    custodian = models.CharField(max_length=120, blank=True)
    opening_balance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    current_balance = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    balance_updated_at = models.DateTimeField(null=True, blank=True)
    balance_last_transaction_id = models.BigIntegerField(null=True, blank=True)
    balance_is_initialized = models.BooleanField(default=False, db_index=True)
    is_default = models.BooleanField(default=False, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_default", "title", "id"]
        constraints = [
            models.UniqueConstraint(fields=["organization", "title"], name="billing_org_cashbox_title_unique"),
            models.CheckConstraint(condition=models.Q(opening_balance__gte=0), name="billing_cashbox_opening_nonnegative"),
            models.UniqueConstraint(
                fields=["organization"],
                condition=models.Q(is_default=True),
                name="billing_org_default_cashbox_unique",
            ),
        ]
        indexes = [models.Index(fields=["organization", "is_active", "id"], name="cashbox_org_active_idx")]
        verbose_name = "صندوق نقدی"
        verbose_name_plural = "صندوق‌های نقدی"

    def save(self, *args, **kwargs):
        creating = self.pk is None
        if self.opening_balance is None or Decimal(self.opening_balance or 0) < 0:
            raise ValidationError({"opening_balance": "موجودی افتتاحیه صندوق فیزیکی نمی‌تواند منفی باشد."})
        old_opening = None if creating else type(self).all_objects.filter(pk=self.pk).values_list("opening_balance", flat=True).first()
        if not creating and old_opening is not None and old_opening != self.opening_balance:
            has_ledger = FinancialTransaction.all_objects.filter(cash_box_id=self.pk).exists()
            has_reconciliation = CashBoxReconciliation.all_objects.filter(cash_box_id=self.pk).exists()
            if has_ledger or has_reconciliation:
                raise ValidationError({"opening_balance": "پس از شروع گردش صندوق، مانده افتتاحیه قابل تغییر نیست؛ مغایرت را از شمارش صندوق ثبت کنید."})
        if self.organization_id:
            if self.is_default:
                type(self).all_objects.filter(organization_id=self.organization_id, is_default=True).exclude(pk=self.pk).update(is_default=False)
            elif creating and not type(self).all_objects.filter(organization_id=self.organization_id, is_default=True).exists():
                self.is_default = True
        super().save(*args, **kwargs)
        from .services.balances import rebuild_balance_object
        if creating or not self.balance_is_initialized:
            rebuild_balance_object(self, write=True)
        elif old_opening is not None and old_opening != self.opening_balance:
            type(self).all_objects.filter(pk=self.pk).update(
                current_balance=models.F("current_balance") + (self.opening_balance - old_opening),
                balance_updated_at=timezone.now(),
            )

    def __str__(self):
        return self.title


class CashBoxReconciliation(TenantOwnedModel):
    cash_box = models.ForeignKey(CashBox, on_delete=models.PROTECT, related_name="reconciliations")
    counted_balance = models.DecimalField(max_digits=18, decimal_places=2)
    expected_balance = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    difference = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    adjustment_applied = models.BooleanField(default=False, db_index=True)
    adjusted_at = models.DateTimeField(null=True, blank=True)
    document_date = models.CharField(max_length=20, blank=True)
    reconciliation_date = models.DateField(default=timezone.localdate, db_index=True)
    note = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="cashbox_reconciliations"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-reconciliation_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(counted_balance__gte=0), name="billing_cashrec_counted_nonnegative"),
        ]
        indexes = [models.Index(fields=["organization", "cash_box", "reconciliation_date"], name="cashrec_org_box_date_idx")]
        verbose_name = "مغایرت‌گیری صندوق"
        verbose_name_plural = "مغایرت‌گیری‌های صندوق"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("رکورد شمارش صندوق قابل ویرایش نیست؛ شمارش جدید ثبت کنید تا تاریخچه ممیزی حفظ شود.")
        if self.counted_balance is None:
            raise ValidationError({"counted_balance": "موجودی شمارش‌شده صندوق الزامی است."})
        if self.counted_balance < 0:
            raise ValidationError({"counted_balance": "موجودی فیزیکی شمارش‌شده نمی‌تواند منفی باشد."})
        if self.document_date:
            self.reconciliation_date = parse_accounting_date(self.document_date)
        if not self.organization_id and self.cash_box_id:
            self.organization_id = getattr(self.cash_box, "organization_id", None)
        if not self.organization_id:
            raise ValidationError({"organization": "فضای کاری مغایرت صندوق مشخص نیست."})
        with transaction.atomic():
            cash_box = CashBox.all_objects.select_for_update().filter(
                pk=self.cash_box_id, organization_id=self.organization_id, is_active=True
            ).first()
            if not cash_box:
                raise ValidationError({"cash_box": "صندوق انتخاب‌شده فعال و متعلق به همین فضای کاری نیست."})
            if self.adjustment_applied:
                fiscal = FiscalYear.all_objects.select_for_update().filter(
                    organization_id=self.organization_id,
                    start_date__lte=self.reconciliation_date,
                    end_date__gte=self.reconciliation_date,
                ).order_by("-start_date").first()
                if fiscal and fiscal.status != "open":
                    raise ValidationError("اعمال مغایرت روی سال مالی بسته مجاز نیست؛ شمارش را بدون اصلاح مانده ثبت کنید.")
                if not fiscal and FiscalYear.all_objects.filter(organization_id=self.organization_id).exists():
                    raise ValidationError("تاریخ اصلاح مغایرت داخل سال مالی باز قرار ندارد.")
            from .services.balances import ledger_cash_balance, rebuild_balance_object
            expected = ledger_cash_balance(cash_box, as_of=self.reconciliation_date)
            self.expected_balance = expected
            self.difference = (self.counted_balance or 0) - expected
            if self.adjustment_applied:
                self.adjusted_at = timezone.now()
            super().save(*args, **kwargs)
            if self.adjustment_applied and self.difference:
                rebuild_balance_object(cash_box, write=True)

    def delete(self, *args, **kwargs):
        raise ValidationError("رکورد مغایرت صندوق حذف نمی‌شود؛ برای حفظ Audit Trail شمارش جدید ثبت کنید.")

    def __str__(self):
        return f"{self.cash_box} - {self.reconciliation_date}"


class CardReader(TenantOwnedModel):
    name = models.CharField(max_length=120)
    terminal_code = models.CharField(max_length=80, blank=True)
    bank = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name="card_readers")
    is_default = models.BooleanField(default=False, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_default", "name"]
        constraints = [
            models.UniqueConstraint(fields=["organization", "name"], name="billing_org_card_reader_name_unique"),
            models.UniqueConstraint(fields=["organization"], condition=models.Q(is_default=True), name="billing_org_default_card_reader_unique"),
        ]
        verbose_name = "کارت‌خوان"
        verbose_name_plural = "کارت‌خوان‌ها"

    def save(self, *args, **kwargs):
        if self.is_default and self.organization_id:
            type(self).all_objects.filter(organization_id=self.organization_id, is_default=True).exclude(pk=self.pk).update(is_default=False)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} - {self.bank.name}"


class AccountParty(TenantOwnedModel):
    KIND = [
        ("customer", "مشتری"),
        ("colleague", "همکار"),
        ("internal_seller", "قطعه فروش داخلی"),
        ("company", "شرکت"),
    ]
    name = models.CharField(max_length=160)
    phone = models.CharField(max_length=30, blank=True)
    external_organization_id = models.PositiveBigIntegerField(
        null=True, blank=True, db_index=True,
        help_text="شناسه سازمان همکار در public schema؛ برای حساب‌های بین‌تعمیرگاهی.",
    )
    kind = models.CharField(max_length=20, choices=KIND, default="customer")
    opening_balance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    current_balance = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    balance_updated_at = models.DateTimeField(null=True, blank=True)
    balance_last_transaction_id = models.BigIntegerField(null=True, blank=True)
    balance_is_initialized = models.BooleanField(default=False, db_index=True)
    ledger_only = models.BooleanField(
        default=False,
        db_index=True,
        help_text="مانده این حساب فقط از اسناد دفتر محاسبه شود و فاکتور به آن اضافه نشود.",
    )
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
    last_debt_reminder_at = models.DateTimeField(null=True, blank=True)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["organization", "name"], name="party_org_name_idx"),
            models.Index(fields=["organization", "phone"], name="party_org_phone_idx"),
            models.Index(fields=["organization", "kind"], name="party_org_kind_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["organization", "external_organization_id"], condition=models.Q(external_organization_id__isnull=False), name="billing_org_external_party_unique"),
        ]

    def save(self, *args, **kwargs):
        creating = self.pk is None
        old_opening = None if creating else type(self).all_objects.filter(pk=self.pk).values_list("opening_balance", flat=True).first()
        super().save(*args, **kwargs)
        from .services.balances import rebuild_balance_object
        if creating or not self.balance_is_initialized:
            rebuild_balance_object(self, write=True)
        elif old_opening is not None and old_opening != self.opening_balance:
            type(self).all_objects.filter(pk=self.pk).update(
                current_balance=models.F("current_balance") + (self.opening_balance - old_opening),
                balance_updated_at=timezone.now(),
            )

    def __str__(self):
        return self.name


class InventoryInvoice(TenantOwnedModel):
    DOCUMENT_TYPES = [
        ("purchase", "فاکتور خرید انبار"),
        ("sale", "فاکتور فروش انبار"),
        ("purchase_return", "فاکتور مرجوعی خرید"),
        ("sale_return", "فاکتور مرجوعی فروش"),
    ]

    document_type = models.CharField(max_length=20, choices=DOCUMENT_TYPES, db_index=True)
    number = models.CharField(max_length=40, default=generate_inventory_invoice_number, db_index=True)
    party = models.ForeignKey(AccountParty, on_delete=models.SET_NULL, null=True, blank=True, related_name="inventory_invoices")
    document_date = models.CharField(max_length=20, blank=True)
    transaction_date = models.DateField(default=timezone.localdate, db_index=True)
    subtotal = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    total_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    settlement_group = models.UUIDField(default=uuid.uuid4, db_index=True, editable=False)
    description = models.TextField(blank=True)
    terms = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_inventory_invoices",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "number"],
                name="billing_inventory_invoice_org_number_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "document_type", "created_at"], name="invdoc_org_type_idx"),
            models.Index(fields=["party", "created_at"], name="invdoc_party_date_idx"),
            models.Index(fields=["organization", "document_type", "transaction_date", "id"], name="invdoc_org_txdate_idx"),
        ]
        verbose_name = "فاکتور خرید و فروش انبار"
        verbose_name_plural = "فاکتورهای خرید و فروش انبار"

    def save(self, *args, **kwargs):
        if self._state.adding and self.document_date:
            self.transaction_date = parse_accounting_date(self.document_date)
        super().save(*args, **kwargs)

    @property
    def payable_amount(self):
        return max(self.subtotal - self.discount_amount + self.tax_amount, 0)

    def __str__(self):
        return f"{self.get_document_type_display()} {self.number}"


class InventoryInvoiceLine(TenantOwnedModel):
    invoice = models.ForeignKey(InventoryInvoice, on_delete=models.CASCADE, related_name="lines")
    part = models.ForeignKey("repairs.InventoryPart", on_delete=models.PROTECT, related_name="invoice_lines")
    description = models.CharField(max_length=180)
    material_details = models.CharField(max_length=300, blank=True)
    delivery_date = models.CharField(max_length=20, blank=True)
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    unit_price = models.DecimalField(max_digits=14, decimal_places=2)
    line_total = models.DecimalField(max_digits=16, decimal_places=2)
    color_breakdown = models.JSONField(default=dict, blank=True, help_text="تعداد خرید/فروش به تفکیک رنگ")
    source_line = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="derived_return_lines",
        help_text="ردیف فاکتور مبدا برای سند مرجوعی",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        verbose_name = "قلم فاکتور انبار"
        verbose_name_plural = "اقلام فاکتور انبار"

    def save(self, *args, **kwargs):
        if not self.organization_id and self.invoice_id:
            self.organization_id = self.invoice.organization_id
        if self.quantity is None or self.quantity <= 0:
            raise ValidationError({"quantity": "تعداد قلم فاکتور باید بیشتر از صفر باشد."})
        if self.unit_price is None or self.unit_price < 0:
            raise ValidationError({"unit_price": "قیمت واحد قلم فاکتور نمی‌تواند منفی باشد."})
        self.line_total = (self.quantity or 0) * (self.unit_price or 0)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.invoice.number} - {self.description}"


class ExpenseCategory(TenantOwnedModel):
    title = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)
    is_recurring_monthly = models.BooleanField(default=False, db_index=True)
    recurring_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    recurring_day = models.PositiveSmallIntegerField(default=1, help_text="روز سررسید ماه از ۱ تا ۲۸")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "title"], name="billing_org_expense_category_unique")]

    def __str__(self):
        return self.title


class PettyCashFund(TenantOwnedModel):
    title = models.CharField(max_length=120)
    custodian = models.CharField(max_length=120, blank=True)
    account_number = models.CharField(max_length=80, blank=True)
    card_number = models.CharField(max_length=40, blank=True)
    opening_balance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    current_balance = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    balance_updated_at = models.DateTimeField(null=True, blank=True)
    balance_last_transaction_id = models.BigIntegerField(null=True, blank=True)
    balance_is_initialized = models.BooleanField(default=False, db_index=True)
    is_active = models.BooleanField(default=True)

    def save(self, *args, **kwargs):
        creating = self.pk is None
        old_opening = None if creating else type(self).all_objects.filter(pk=self.pk).values_list("opening_balance", flat=True).first()
        super().save(*args, **kwargs)
        from .services.balances import rebuild_balance_object
        if creating or not self.balance_is_initialized:
            rebuild_balance_object(self, write=True)
        elif old_opening is not None and old_opening != self.opening_balance:
            type(self).all_objects.filter(pk=self.pk).update(
                current_balance=models.F("current_balance") + (self.opening_balance - old_opening),
                balance_updated_at=timezone.now(),
            )

    def __str__(self):
        return self.title




class FiscalYear(TenantOwnedModel):
    STATUS_CHOICES = [
        ("open", "باز"),
        ("closed", "بسته‌شده"),
    ]

    title = models.CharField(max_length=80)
    start_date = models.DateField(db_index=True)
    end_date = models.DateField(db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="open", db_index=True)
    opening_snapshot = models.JSONField(default=dict, blank=True)
    closing_snapshot = models.JSONField(default=dict, blank=True)
    closing_note = models.TextField(blank=True)
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="opened_fiscal_years")
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="closed_fiscal_years")
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start_date", "-id"]
        # Keep the order aligned with the historical migration state. Django
        # compares constraint lists when checking for migration drift.
        constraints = [
            models.UniqueConstraint(fields=["organization", "start_date"], name="billing_org_fiscal_start_unique"),
            models.CheckConstraint(condition=models.Q(end_date__gte=models.F("start_date")), name="billing_fiscal_end_after_start"),
            models.UniqueConstraint(
                fields=["organization"],
                condition=models.Q(status="open"),
                name="billing_one_open_fiscal_year_per_org",
            ),
        ]
        verbose_name = "سال مالی"
        verbose_name_plural = "سال‌های مالی"

    @property
    def is_open(self):
        return self.status == "open"

    def save(self, *args, **kwargs):
        if self.status not in {value for value, _label in self.STATUS_CHOICES}:
            raise ValidationError({"status": "وضعیت سال مالی معتبر نیست."})
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "تاریخ پایان سال مالی نمی‌تواند قبل از تاریخ شروع باشد."})
        if self.organization_id and self.start_date and self.end_date:
            overlap = type(self).all_objects.filter(
                organization_id=self.organization_id,
                start_date__lte=self.end_date,
                end_date__gte=self.start_date,
            )
            if self.pk:
                overlap = overlap.exclude(pk=self.pk)
            if overlap.exists():
                raise ValidationError("بازه این سال مالی با یک دوره مالی دیگر هم‌پوشانی دارد.")
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class FinancialTransaction(TenantOwnedModel):
    KIND = [
        ("receipt", "دریافت"),
        ("payment", "پرداخت"),
        ("expense", "هزینه"),
        ("petty_in", "شارژ تنخواه"),
        ("petty_out", "خرج از تنخواه"),
        ("party_debt", "بدهکار شدن طرف حساب"),
        ("party_credit", "بستانکار شدن / بازگشت بدهی طرف حساب"),
        ("outsource_payable", "بدهی واسپاری تعمیر"),
        ("outsource_income", "درآمد واسپاری تعمیر"),
        ("purchase", "خرید قطعه"),
        ("sale", "فروش قطعه"),
        ("sale_return", "مرجوعی فروش / زیان"),
        ("cash_withdrawal", "انتقال بانک به صندوق"),
        ("cash_deposit", "انتقال صندوق به بانک"),
    ]
    METHOD = [
        ("cash", "نقدی"),
        ("card", "کارت"),
        ("transfer", "حواله/کارت به کارت"),
        ("check", "چک"),
        ("gateway", "درگاه"),
        ("credit", "نسیه"),
    ]

    kind = models.CharField(max_length=20, choices=KIND)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    method = models.CharField(max_length=20, choices=METHOD, default="cash")
    party = models.ForeignKey(AccountParty, on_delete=models.SET_NULL, null=True, blank=True)
    bank = models.ForeignKey(BankAccount, on_delete=models.SET_NULL, null=True, blank=True)
    card_reader = models.ForeignKey(CardReader, on_delete=models.SET_NULL, null=True, blank=True, related_name="transactions")
    petty_cash = models.ForeignKey(PettyCashFund, on_delete=models.SET_NULL, null=True, blank=True)
    cash_box = models.ForeignKey(CashBox, on_delete=models.SET_NULL, null=True, blank=True, related_name="transactions")
    expense_category = models.ForeignKey(ExpenseCategory, on_delete=models.SET_NULL, null=True, blank=True)
    invoice = models.ForeignKey(Invoice, on_delete=models.SET_NULL, null=True, blank=True)
    inventory_invoice = models.ForeignKey(
        InventoryInvoice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transactions",
    )
    repair_issue_cost = models.ForeignKey(
        "repairs.RepairIssueCost",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="financial_transactions",
        help_text="منبع خرید نسیه ثبت‌شده از جزئیات تعمیر",
    )
    description = models.CharField(max_length=240, blank=True)
    document_number = models.CharField(max_length=80, blank=True, db_index=True)
    idempotency_key = models.CharField(max_length=120, blank=True, default="", db_index=True)
    settlement_group = models.UUIDField(null=True, blank=True, db_index=True, help_text="گروه تسویه چندروشی یک رویداد")
    document_date = models.CharField(max_length=20, blank=True)
    transaction_date = models.DateField(default=timezone.localdate, db_index=True)
    fiscal_year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, null=True, blank=True, related_name="transactions")
    is_immutable = models.BooleanField(
        default=False,
        db_index=True,
        help_text="سندهای آرشیوی مهاجرت‌شده فقط با سند اصلاحی قابل اصلاح هستند.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "repair_issue_cost"],
                condition=models.Q(kind="purchase", repair_issue_cost__isnull=False),
                name="billing_unique_credit_purchase_per_issue",
            ),
            models.UniqueConstraint(
                fields=["organization", "idempotency_key"],
                condition=models.Q(idempotency_key__gt=""),
                name="billing_org_idempotency_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "kind", "created_at"], name="fintx_org_kind_idx"),
            models.Index(fields=["party", "created_at"], name="fintx_party_date_idx"),
            models.Index(fields=["organization", "transaction_date", "id"], name="fintx_org_date_id_idx"),
            models.Index(fields=["organization", "kind", "transaction_date", "id"], name="fintx_kind_date_id_idx"),
            models.Index(fields=["bank", "transaction_date", "id"], name="fintx_bank_date_id_idx"),
            models.Index(fields=["petty_cash", "transaction_date", "id"], name="fintx_petty_date_id_idx"),
            models.Index(fields=["cash_box", "transaction_date", "id"], name="fintx_cashbox_date_idx"),
            models.Index(fields=["invoice", "created_at", "id"], name="fintx_invoice_date_idx"),
            models.Index(fields=["method", "transaction_date", "id"], name="fintx_method_date_idx"),
        ]

    def save(self, *args, **kwargs):
        skip_sync = kwargs.pop("_skip_derived_sync", False)
        allow_immutable_update = kwargs.pop("_allow_immutable_update", False)
        if self.pk and not allow_immutable_update:
            locked = type(self).all_objects.filter(pk=self.pk, is_immutable=True).exists()
            if locked:
                raise ValidationError("سند مهاجرت‌شده تغییرناپذیر است؛ سند اصلاحی/برگشتی ثبت کنید.")

        valid_kinds = {value for value, _label in self.KIND}
        valid_methods = {value for value, _label in self.METHOD}
        errors = {}
        if not self.organization_id:
            # Financial ledger writes fail closed. Generic TenantOwnedModel
            # still has a legacy default-organization fallback, but applying it
            # to accounting rows can silently book money into the wrong tenant.
            relation_org_ids = []
            for relation_name in ("bank", "petty_cash", "cash_box", "party", "invoice", "inventory_invoice", "repair_issue_cost", "fiscal_year"):
                try:
                    related = getattr(self, relation_name, None)
                except Exception:
                    related = None
                related_org_id = getattr(related, "organization_id", None) if related is not None else None
                if related_org_id:
                    relation_org_ids.append(related_org_id)
            if relation_org_ids:
                if len(set(relation_org_ids)) == 1:
                    self.organization_id = relation_org_ids[0]
                else:
                    errors["organization"] = "روابط سند مالی به چند فضای کاری متفاوت اشاره می‌کنند."
            if not self.organization_id:
                from saas.context import get_current_organization_id
                self.organization_id = get_current_organization_id()
            if not self.organization_id:
                errors["organization"] = "سازمان سند مالی مشخص نیست؛ ثبت سند بدون Tenant Context مجاز نیست."
        if self.amount is None or self.amount <= 0:
            errors["amount"] = "مبلغ سند مالی باید بیشتر از صفر باشد."
        if self.kind not in valid_kinds:
            errors["kind"] = "نوع سند مالی معتبر نیست."
        if self.method not in valid_methods:
            errors["method"] = "روش پرداخت سند مالی معتبر نیست."
        if self._state.adding and self.document_date:
            try:
                self.transaction_date = parse_accounting_date(self.document_date)
            except ValidationError as exc:
                errors["document_date"] = " ".join(exc.messages)
        if self.method in {"cash", "credit"} and self.bank_id and self.kind not in {"petty_in"}:
            errors["bank"] = "برای روش نقدی یا نسیه نباید حساب بانکی به سند متصل باشد."
        if self.method in {"card", "transfer"} and not self.bank_id:
            errors["bank"] = "برای روش کارت یا حواله، حساب بانکی الزامی است."
        if self.bank_id and self.organization_id:
            if not BankAccount.all_objects.filter(pk=self.bank_id, organization_id=self.organization_id, is_active=True).exists():
                errors["bank"] = "حساب بانکی انتخاب‌شده فعال و متعلق به همین فضای کاری نیست."
        if self.kind in {"party_debt", "party_credit"} and not self.party_id:
            errors["party"] = "برای سند بدهکار/بستانکار، طرف حساب الزامی است."
        if self.method == "credit" and self.kind in {"sale", "purchase", "sale_return"} and not self.party_id:
            errors["party"] = "برای فروش، خرید یا مرجوعی نسیه، طرف حساب الزامی است."
        if self.kind in {"petty_in", "petty_out"}:
            if not self.petty_cash_id:
                errors["petty_cash"] = "برای گردش تنخواه، صندوق تنخواه الزامی است."
            if self.card_reader_id:
                errors["card_reader"] = "گردش تنخواه نمی‌تواند به کارت‌خوان متصل باشد."
            if self.kind == "petty_in":
                if not self.bank_id:
                    errors["bank"] = "برای شارژ تنخواه، حساب بانکی مبدأ الزامی است."
                if self.method != "transfer":
                    errors["method"] = "شارژ تنخواه از بانک باید با روش انتقال ثبت شود."
            elif self.kind == "petty_out":
                if self.bank_id:
                    errors["bank"] = "خرج تنخواه نباید مستقیماً به حساب بانکی متصل باشد."
                if self.method != "cash":
                    errors["method"] = "خرج تنخواه باید از خود صندوق تنخواه ثبت شود."
        elif self.petty_cash_id:
            errors["petty_cash"] = "صندوق تنخواه فقط برای اسناد شارژ یا خرج تنخواه مجاز است."

        cash_movement_kinds = {"receipt", "payment", "expense", "purchase", "sale", "sale_return"}
        cash_transfer_kinds = {"cash_withdrawal", "cash_deposit"}
        if self.kind in cash_transfer_kinds:
            if self.method != "transfer":
                errors["method"] = "انتقال بانک و صندوق باید با روش انتقال داخلی ثبت شود."
            if not self.bank_id:
                errors["bank"] = "برای انتقال بین بانک و صندوق، حساب بانکی الزامی است."
            if not self.cash_box_id:
                errors["cash_box"] = "برای انتقال بین بانک و صندوق، صندوق نقدی الزامی است."
            if self.party_id or self.invoice_id or self.inventory_invoice_id or self.petty_cash_id or self.card_reader_id:
                errors["kind"] = "انتقال داخلی بانک و صندوق نباید به طرف حساب، فاکتور، تنخواه یا کارت‌خوان متصل باشد."
        elif self.method == "cash" and self.kind in cash_movement_kinds:
            if not self.cash_box_id and self.organization_id:
                default_box = CashBox.all_objects.filter(organization_id=self.organization_id, is_active=True, is_default=True).only("id").first()
                if not default_box:
                    default_box = CashBox.all_objects.filter(organization_id=self.organization_id, is_active=True).only("id").order_by("id").first()
                if not default_box:
                    default_box = CashBox.all_objects.create(
                        organization_id=self.organization_id, title="صندوق اصلی", is_default=True, is_active=True
                    )
                self.cash_box_id = default_box.pk
                if kwargs.get("update_fields") is not None:
                    kwargs["update_fields"] = set(kwargs["update_fields"]) | {"cash_box"}
            if not self.cash_box_id:
                errors["cash_box"] = "برای گردش نقدی، صندوق فیزیکی مقصد/مبدأ الزامی است."
        elif self.cash_box_id:
            errors["cash_box"] = "صندوق نقدی فقط برای گردش نقدی یا انتقال داخلی بانک↔صندوق مجاز است."

        if self.cash_box_id and self.organization_id:
            if not CashBox.all_objects.filter(pk=self.cash_box_id, organization_id=self.organization_id, is_active=True).exists():
                errors["cash_box"] = "صندوق انتخاب‌شده فعال و متعلق به همین فضای کاری نیست."
        if self.card_reader_id:
            if self.method != "card":
                errors["card_reader"] = "اتصال کارت‌خوان فقط برای روش پرداخت کارت مجاز است."
            reader_qs = CardReader.all_objects.filter(pk=self.card_reader_id)
            if self.organization_id:
                reader_qs = reader_qs.filter(organization_id=self.organization_id)
            reader = reader_qs.only("bank_id").first()
            if reader:
                if self.bank_id and self.bank_id != reader.bank_id:
                    errors["bank"] = "حساب بانکی سند با حساب متصل به کارت‌خوان یکسان نیست."
                elif not self.bank_id:
                    self.bank_id = reader.bank_id
                    if kwargs.get("update_fields") is not None:
                        kwargs["update_fields"] = set(kwargs["update_fields"]) | {"bank"}
            else:
                errors["card_reader"] = "کارت‌خوان انتخاب‌شده در این فضای کاری معتبر نیست."
        if errors:
            raise ValidationError(errors)

        tracked_fields = (
            "kind", "method", "amount", "bank_id", "petty_cash_id", "cash_box_id", "party_id", "invoice_id",
            "transaction_date", "organization_id",
        )
        if not self.fiscal_year_id and self.organization_id:
            self.fiscal_year = FiscalYear.all_objects.filter(
                organization_id=self.organization_id,
                status="open",
                start_date__lte=self.transaction_date,
                end_date__gte=self.transaction_date,
            ).order_by("-start_date").first()
        if self.organization_id and not self.fiscal_year_id and FiscalYear.all_objects.filter(organization_id=self.organization_id).exists():
            raise ValidationError("تاریخ سند داخل سال مالی باز قرار ندارد؛ ابتدا دوره صحیح را تعریف یا باز کنید.")
        if self.fiscal_year_id:
            fiscal = FiscalYear.all_objects.filter(pk=self.fiscal_year_id).only(
                "organization_id", "start_date", "end_date", "status"
            ).first()
            if not fiscal:
                raise ValidationError("سال مالی متصل به سند معتبر نیست.")
            if self.organization_id and fiscal.organization_id != self.organization_id:
                raise ValidationError("سال مالی سند متعلق به فضای کاری دیگری است.")
            if not (fiscal.start_date <= self.transaction_date <= fiscal.end_date):
                raise ValidationError("تاریخ سند خارج از بازه سال مالی انتخاب‌شده است.")
            if fiscal.status == "closed":
                raise ValidationError("سال مالی این سند بسته شده است؛ اصلاح باید با سند اصلاحی در دوره باز ثبت شود.")
        closed_period = FiscalYear.all_objects.filter(
            organization_id=self.organization_id, status="closed",
            start_date__lte=self.transaction_date, end_date__gte=self.transaction_date,
        ).exists()
        if closed_period:
            raise ValidationError("تاریخ سند داخل یک سال مالی بسته‌شده است.")
        with transaction.atomic():
            if self.fiscal_year_id:
                locked_fiscal = FiscalYear.all_objects.select_for_update().filter(pk=self.fiscal_year_id).only(
                    "organization_id", "start_date", "end_date", "status"
                ).first()
                if not locked_fiscal:
                    raise ValidationError("سال مالی متصل به سند معتبر نیست.")
                if locked_fiscal.organization_id != self.organization_id:
                    raise ValidationError("سال مالی سند متعلق به فضای کاری دیگری است.")
                if not (locked_fiscal.start_date <= self.transaction_date <= locked_fiscal.end_date):
                    raise ValidationError("تاریخ سند خارج از بازه سال مالی انتخاب‌شده است.")
                if locked_fiscal.status != "open":
                    raise ValidationError("سال مالی این سند بسته شده است؛ ثبت یا ویرایش مستقیم مجاز نیست.")
            old_values = None
            if self.pk and not skip_sync:
                old_values = type(self).all_objects.select_for_update().filter(pk=self.pk).values(*tracked_fields).first()
            new_values = {field: getattr(self, field) for field in tracked_fields}

            # A physical cash box must never become negative, including when an
            # existing ledger row is edited. ``current_balance`` still includes
            # the old contribution at this point, so project the final balance
            # by reversing the old row and applying the new row under a row lock.
            cash_in_kinds = {"receipt", "sale", "cash_withdrawal"}
            cash_out_kinds = {"payment", "expense", "purchase", "sale_return", "cash_deposit"}

            def cash_contribution(values):
                box_id = values.get("cash_box_id") if values else None
                if not box_id:
                    return None, Decimal("0")
                kind = values.get("kind")
                amount = Decimal(values.get("amount") or 0)
                if kind in cash_in_kinds:
                    return box_id, amount
                if kind in cash_out_kinds:
                    return box_id, -amount
                return box_id, Decimal("0")

            old_box_id, old_cash_delta = cash_contribution(old_values)
            new_box_id, new_cash_delta = cash_contribution(new_values)
            affected_box_ids = sorted({box_id for box_id in (old_box_id, new_box_id) if box_id})
            if affected_box_ids:
                from .services.balances import rebuild_balance_object
                locked_boxes = {
                    row.pk: row
                    for row in CashBox.all_objects.select_for_update().filter(
                        pk__in=affected_box_ids, organization_id=self.organization_id, is_active=True
                    ).order_by("pk")
                }
                if len(locked_boxes) != len(affected_box_ids):
                    raise ValidationError({"cash_box": "صندوق نقدی معتبر و فعال نیست."})
                for box_id in affected_box_ids:
                    locked_box = locked_boxes[box_id]
                    available_cash = (
                        Decimal(locked_box.current_balance or 0)
                        if locked_box.balance_is_initialized
                        else Decimal(rebuild_balance_object(locked_box, write=True) or 0)
                    )
                    projected = available_cash
                    if old_box_id == box_id:
                        projected -= old_cash_delta
                    if new_box_id == box_id:
                        projected += new_cash_delta
                    # Do not reject a cash receipt merely because a historic
                    #/imported drawer balance is already negative.  Only a
                    # write that *reduces* the available cash may be blocked.
                    # This keeps incoming cash responsive and lets the drawer
                    # recover without weakening the outflow safeguard.
                    net_cash_change = projected - available_cash
                    if projected < 0 and net_cash_change < 0:
                        raise ValidationError({"amount": "این ثبت/ویرایش موجودی فیزیکی صندوق را منفی می‌کند."})
            if self._state.adding and self.cash_box_id and CashBoxReconciliation.all_objects.filter(
                cash_box_id=self.cash_box_id, organization_id=self.organization_id, adjustment_applied=True,
                reconciliation_date__gte=self.transaction_date,
            ).exists():
                raise ValidationError("برای این صندوق شمارش قطعی در این تاریخ یا بعد از آن ثبت شده است؛ سند نقدی عقب‌تاریخ مجاز نیست.")
            if old_values and old_values != new_values:
                reconciliation_locked = False
                old_cash_box_id = old_values.get("cash_box_id")
                old_transaction_date = old_values.get("transaction_date")
                if old_cash_box_id and old_transaction_date:
                    reconciliation_locked = CashBoxReconciliation.all_objects.filter(
                        cash_box_id=old_cash_box_id, organization_id=old_values.get("organization_id"), adjustment_applied=True,
                        reconciliation_date__gte=old_transaction_date,
                    ).exists()
                if not reconciliation_locked and self.cash_box_id:
                    reconciliation_locked = CashBoxReconciliation.all_objects.filter(
                        cash_box_id=self.cash_box_id, organization_id=self.organization_id, adjustment_applied=True,
                        reconciliation_date__gte=self.transaction_date,
                    ).exists()
                if reconciliation_locked:
                    raise ValidationError("این گردش نقدی در بازه‌ای قرار دارد که شمارش قطعی صندوق برای آن اعمال شده است؛ برای حفظ Audit Trail قابل تغییر نیست.")
            super().save(*args, **kwargs)
            if not skip_sync:
                if old_values != new_values:
                    from .services.balances import sync_transaction_balances
                    from .services.summaries import sync_transaction_summaries
                    sync_transaction_balances(self, old_values)
                    sync_transaction_summaries(self, old_values)

    def delete(self, *args, **kwargs):
        if self.is_immutable:
            raise ValidationError("سند مهاجرت‌شده حذف نمی‌شود؛ سند اصلاحی/برگشتی ثبت کنید.")
        with transaction.atomic():
            if self.cash_box_id and CashBoxReconciliation.all_objects.filter(
                cash_box_id=self.cash_box_id, organization_id=self.organization_id, adjustment_applied=True,
                reconciliation_date__gte=self.transaction_date,
            ).exists():
                raise ValidationError("این گردش نقدی در شمارش قطعی صندوق لحاظ شده و برای حفظ Audit Trail قابل حذف نیست.")
            if self.fiscal_year_id:
                locked_fiscal = FiscalYear.all_objects.select_for_update().filter(pk=self.fiscal_year_id).only("status").first()
                if locked_fiscal and locked_fiscal.status != "open":
                    raise ValidationError("سند دوره بسته‌شده حذف نمی‌شود؛ سند اصلاحی ثبت کنید.")
            from .services.balances import reverse_transaction_balances
            from .services.summaries import reverse_transaction_summaries
            result = super().delete(*args, **kwargs)
            reverse_transaction_balances(self)
            reverse_transaction_summaries(self)
            return result

    def __str__(self):
        return f"{self.get_kind_display()} - {self.amount}"


class FinancialSummaryBase(TenantOwnedModel):
    receipt_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    payment_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    expense_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    purchase_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    sale_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    sale_return_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    petty_in_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    petty_out_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    party_debt_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    transaction_count = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class FinancialDailySummary(FinancialSummaryBase):
    outsource_payable_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    outsource_income_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    date = models.DateField(db_index=True)

    class Meta:
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["organization", "date"], name="billing_daily_org_date_unique"),
        ]
        indexes = [models.Index(fields=["organization", "date"], name="finday_org_date_idx")]

    def __str__(self):
        return str(self.date)


class FinancialMonthlySummary(FinancialSummaryBase):
    outsource_payable_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    outsource_income_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(12)])

    class Meta:
        ordering = ["-year", "-month"]
        constraints = [
            models.UniqueConstraint(fields=["organization", "year", "month"], name="billing_month_org_period_unique"),
        ]
        indexes = [models.Index(fields=["organization", "year", "month"], name="finmon_org_period_idx")]

    def __str__(self):
        return f"{self.year:04d}-{self.month:02d}"


class CheckBook(TenantOwnedModel):
    bank = models.ForeignKey(BankAccount, on_delete=models.CASCADE, related_name="checkbooks")
    title = models.CharField(max_length=120)
    series = models.CharField(max_length=60, blank=True)
    start_number = models.CharField(max_length=80, blank=True)
    end_number = models.CharField(max_length=80, blank=True)
    next_number = models.CharField(max_length=80, blank=True)
    is_active = models.BooleanField(default=True)
    note = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["bank__name", "title"]
        verbose_name = "دسته چک"
        verbose_name_plural = "دسته چک‌ها"

    def save(self, *args, **kwargs):
        if not self.bank_id:
            raise ValidationError({"bank": "حساب بانکی دسته‌چک الزامی است."})
        bank = BankAccount.all_objects.filter(pk=self.bank_id).only("organization_id", "is_active").first()
        if not bank or not bank.is_active:
            raise ValidationError({"bank": "حساب بانکی دسته‌چک باید فعال باشد."})
        if self.organization_id and bank.organization_id != self.organization_id:
            raise ValidationError({"bank": "حساب بانکی دسته‌چک متعلق به این فضای کاری نیست."})
        if not self.organization_id:
            self.organization_id = bank.organization_id
        super().save(*args, **kwargs)

    def __str__(self):
        bank_name = self.bank.name if self.bank_id else "بدون حساب"
        return f"{self.title} - {bank_name}"

    def consume_next_number(self):
        current = (self.next_number or self.start_number or "").strip()
        if not current or not current.isdigit():
            return current

        width = len(current)
        candidate = int(current)
        end = int(self.end_number) if self.end_number and self.end_number.isdigit() else None

        # A manually issued cheque can be ahead of next_number. Auto numbering
        # must skip it instead of repeatedly failing on the same duplicate.
        while end is None or candidate <= end:
            number = str(candidate).zfill(width)
            if not self.checks.filter(number=number).exists():
                break
            candidate += 1
        else:
            number = ""

        if end is not None and candidate > end:
            self.next_number = ""
            self.is_active = False
            self.save(update_fields=["next_number", "is_active"])
            return ""

        next_candidate = candidate + 1
        while end is None or next_candidate <= end:
            next_number = str(next_candidate).zfill(width)
            if not self.checks.filter(number=next_number).exists():
                break
            next_candidate += 1

        if end is not None and next_candidate > end:
            self.next_number = ""
            self.is_active = False
            self.save(update_fields=["next_number", "is_active"])
        else:
            self.next_number = str(next_candidate).zfill(width)
            self.save(update_fields=["next_number"])
        return number


class Check(TenantOwnedModel):
    STATUS = [
        ("received", "دریافتی / در جریان"),
        ("issued", "صادره / در انتظار پاس"),
        ("spent", "خرج‌شده / واگذار شده"),
        ("cashed", "پاس‌شده / وصول شده"),
        ("returned", "برگشتی / پاس‌نشده"),
        ("returned_to_owner", "برگردانده‌شده به صاحب"),
    ]
    number = models.CharField(max_length=80)
    owner_name = models.CharField(max_length=160, blank=True)
    owner_national_id = models.CharField(max_length=10, blank=True, default="", validators=[NATIONAL_CODE_VALIDATOR])
    bank_name = models.CharField(max_length=120, blank=True, default="")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    received_date = models.CharField(max_length=20, blank=True, default="")
    issued_date = models.CharField(max_length=20, blank=True, default="")
    due_date = models.CharField(max_length=20)
    due_date_gregorian = models.DateField(
        null=True,
        blank=True,
        db_index=True,
        help_text="تاریخ نرمال‌شده برای گزارش و ایندکس؛ متن شمسی همچنان حفظ می‌شود.",
    )
    recipient_national_id = models.CharField(max_length=10, default="", validators=[NATIONAL_CODE_VALIDATOR])
    party = models.ForeignKey(AccountParty, on_delete=models.SET_NULL, null=True, blank=True)
    spent_to = models.ForeignKey(AccountParty, on_delete=models.SET_NULL, null=True, blank=True, related_name="checks_spent_to_party")
    spent_date = models.CharField(max_length=20, blank=True)
    spent_note = models.CharField(max_length=240, blank=True)
    cleared_date = models.CharField(max_length=20, blank=True, default="")
    returned_date = models.CharField(max_length=20, blank=True, default="")
    return_reason = models.CharField(max_length=300, blank=True, default="")
    returned_to_owner_date = models.CharField(max_length=20, blank=True, default="")
    returned_to_owner_note = models.CharField(max_length=300, blank=True, default="")
    owner_sms_sent_at = models.DateTimeField(null=True, blank=True)
    owner_sms_body = models.TextField(blank=True, default="")
    debt_transaction = models.ForeignKey(FinancialTransaction, on_delete=models.SET_NULL, null=True, blank=True, related_name="checks_debted_by_return")
    origin_transaction = models.ForeignKey(
        FinancialTransaction, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="checks_as_origin_transaction",
        help_text="سند اولیه دریافت یا صدور چک.",
    )
    transfer_transaction = models.ForeignKey(
        FinancialTransaction, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="checks_as_transfer_transaction",
        help_text="سند واگذاری چک دریافتی به طرف حساب دیگر.",
    )
    clear_transaction = models.ForeignKey(
        FinancialTransaction, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="checks_as_clear_transaction",
        help_text="سند ورود/خروج بانکی در زمان وصول یا پاس شدن چک.",
    )
    bounce_counterparty_transaction = models.ForeignKey(
        FinancialTransaction, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="checks_as_bounce_counterparty_transaction",
        help_text="سند برگشت اثر واگذاری/صدور چک روی طرف حساب مقابل.",
    )
    bank = models.ForeignKey(BankAccount, on_delete=models.SET_NULL, null=True, blank=True)
    checkbook = models.ForeignKey(CheckBook, on_delete=models.SET_NULL, null=True, blank=True, related_name="checks")
    issued_to_name = models.CharField(max_length=160, blank=True)
    issued_reason = models.CharField(max_length=240, blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default="received")
    description = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date", "-created_at"]
        indexes = [
            models.Index(
                fields=["organization", "status", "due_date_gregorian", "id"],
                name="check_org_status_due_idx",
            ),
            models.Index(
                fields=["organization", "status", "created_at", "id"],
                name="check_org_status_new_idx",
            ),
        ]

    @staticmethod
    def normalized_due_date(value):
        value = str(value or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
        value = value.strip().replace("-", "/")
        try:
            import jdatetime

            year, month, day = (int(piece) for piece in value.split("/")[:3])
            if year < 1700:
                return jdatetime.date(year, month, day).togregorian()
            return date(year, month, day)
        except (ImportError, TypeError, ValueError):
            return None

    def save(self, *args, **kwargs):
        if self.amount is None or self.amount <= 0:
            raise ValidationError({"amount": "مبلغ چک باید بیشتر از صفر باشد."})
        if self.checkbook_id:
            checkbook = CheckBook.all_objects.select_related("bank").filter(pk=self.checkbook_id).first()
            if not checkbook:
                raise ValidationError({"checkbook": "دسته‌چک انتخاب‌شده معتبر نیست."})
            if self.organization_id and checkbook.organization_id != self.organization_id:
                raise ValidationError({"checkbook": "دسته‌چک متعلق به فضای کاری دیگری است."})
            if not self.organization_id:
                self.organization_id = checkbook.organization_id
            if self.bank_id and self.bank_id != checkbook.bank_id:
                raise ValidationError({"bank": "حساب بانکی چک با حساب دسته‌چک یکسان نیست."})
            if not self.bank_id:
                self.bank_id = checkbook.bank_id
            number = str(self.number or "").strip()
            if not number.isdigit():
                raise ValidationError({"number": "شماره چک صادره باید عددی باشد."})
            if checkbook.start_number and checkbook.start_number.isdigit() and int(number) < int(checkbook.start_number):
                raise ValidationError({"number": "شماره چک قبل از محدوده دسته‌چک است."})
            if checkbook.end_number and checkbook.end_number.isdigit() and int(number) > int(checkbook.end_number):
                raise ValidationError({"number": "شماره چک بعد از محدوده دسته‌چک است."})
            duplicate = Check.all_objects.filter(checkbook_id=self.checkbook_id, number=number)
            if self.pk:
                duplicate = duplicate.exclude(pk=self.pk)
            if duplicate.exists():
                raise ValidationError({"number": "این شماره قبلاً از همین دسته‌چک استفاده شده است."})
        if self.due_date:
            self.due_date_gregorian = self.normalized_due_date(self.due_date)
            update_fields = kwargs.get("update_fields")
            if update_fields is not None and "due_date" in update_fields:
                kwargs["update_fields"] = set(update_fields) | {"due_date_gregorian"}
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.number} - {self.amount}"


class PaymentGatewaySetting(TenantOwnedModel):
    # Platform-wide gateway credentials live outside tenant data.
    skip_auto_organization = True

    GATEWAY_CHOICES = [
        ("sep", "پرداخت الکترونیک سامان (سپ)"),
        ("zarinpal", "زرین‌پال"),
        ("zibal", "زیبال"),
        ("mellat", "به‌پرداخت ملت"),
        ("sadad", "پرداخت الکترونیک سداد"),
    ]

    DEFAULT_ENDPOINTS = {
        "sep": {
            "request_url": "https://sep.shaparak.ir/onlinepg/onlinepg",
            "payment_url": "https://sep.shaparak.ir/OnlinePG/SendToken",
            "verify_url": "https://sep.shaparak.ir/verifyTxnRandomSessionkey/ipg/VerifyTransaction",
        },
        "zarinpal": {
            "request_url": "https://payment.zarinpal.com/pg/v4/payment/request.json",
            "payment_url": "https://payment.zarinpal.com/pg/StartPay",
            "verify_url": "https://payment.zarinpal.com/pg/v4/payment/verify.json",
        },
        "zibal": {
            "request_url": "https://gateway.zibal.ir/v1/request",
            "payment_url": "https://gateway.zibal.ir/start",
            "verify_url": "https://gateway.zibal.ir/v1/verify",
        },
        "mellat": {
            "request_url": "https://bpm.shaparak.ir/pgwchannel/services/pgw",
            "payment_url": "https://bpm.shaparak.ir/pgwchannel/startpay.mellat",
            "verify_url": "https://bpm.shaparak.ir/pgwchannel/services/pgw",
        },
        "sadad": {
            "request_url": "https://sadad.shaparak.ir/VPG/api/v0/Request/PaymentRequest",
            "payment_url": "https://sadad.shaparak.ir/VPG/Purchase/Index",
            "verify_url": "https://sadad.shaparak.ir/VPG/api/v0/Advice/Verify",
        },
    }

    gateway = models.CharField(max_length=20, choices=GATEWAY_CHOICES)
    is_active = models.BooleanField(default=False)
    is_default = models.BooleanField(default=False)
    sandbox = models.BooleanField(default=False)
    merchant_id = models.CharField(max_length=180, blank=True)
    terminal_id = models.CharField(max_length=180, blank=True)
    username = models.CharField(max_length=180, blank=True)
    password_encrypted = models.TextField(blank=True)
    api_key_encrypted = models.TextField(blank=True)
    request_url = models.URLField(max_length=500, blank=True)
    payment_url = models.URLField(max_length=500, blank=True)
    verify_url = models.URLField(max_length=500, blank=True)
    timeout_seconds = models.PositiveSmallIntegerField(default=20)
    description = models.CharField(max_length=260, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["gateway"]
        verbose_name = "تنظیمات درگاه پرداخت"
        verbose_name_plural = "تنظیمات درگاه‌های پرداخت"
        constraints = [
            models.UniqueConstraint(fields=["organization", "gateway"], name="billing_org_gateway_unique"),
            models.UniqueConstraint(fields=["gateway"], condition=Q(organization__isnull=True), name="billing_global_gateway_unique"),
        ]

    @staticmethod
    def _fernet():
        import base64
        import hashlib
        from cryptography.fernet import Fernet
        from django.conf import settings

        key = base64.urlsafe_b64encode(hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest())
        return Fernet(key)

    @classmethod
    def _encrypt_secret(cls, value):
        value = (value or "").strip()
        if not value:
            return ""
        return cls._fernet().encrypt(value.encode("utf-8")).decode("ascii")

    @classmethod
    def _decrypt_secret(cls, value):
        if not value:
            return ""
        try:
            return cls._fernet().decrypt(value.encode("ascii")).decode("utf-8")
        except Exception:
            return ""

    def set_password(self, value):
        self.password_encrypted = self._encrypt_secret(value)

    def get_password(self):
        return self._decrypt_secret(self.password_encrypted)

    def set_api_key(self, value):
        self.api_key_encrypted = self._encrypt_secret(value)

    def get_api_key(self):
        return self._decrypt_secret(self.api_key_encrypted)

    def apply_default_endpoints(self, force=False):
        defaults = self.DEFAULT_ENDPOINTS.get(self.gateway, {})
        for field, value in defaults.items():
            if force or not getattr(self, field):
                setattr(self, field, value)

    @classmethod
    def _allowed_endpoint_hosts(cls):
        hosts = {
            (urlsplit(url).hostname or "").lower()
            for endpoints in cls.DEFAULT_ENDPOINTS.values()
            for url in endpoints.values()
        }
        hosts.update(
            item.strip().lower()
            for item in getattr(settings, "PAYMENT_ALLOWED_ENDPOINT_HOSTS", [])
            if item.strip()
        )
        # ZarinPal's sandbox start page is selected at runtime.
        hosts.add("sandbox.zarinpal.com")
        return hosts

    @classmethod
    def _validate_endpoint(cls, value, field_name):
        parsed = urlsplit(value or "")
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not host or parsed.username or parsed.password or parsed.fragment:
            raise ValidationError({field_name: "آدرس درگاه باید HTTPS معتبر و بدون اطلاعات کاربری یا fragment باشد."})
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address and (address.is_private or address.is_loopback or address.is_link_local or address.is_reserved):
            raise ValidationError({field_name: "آدرس داخلی/خصوصی برای درگاه مجاز نیست."})
        allowed = cls._allowed_endpoint_hosts()
        if not any(host == item or host.endswith(f".{item}") for item in allowed):
            raise ValidationError({field_name: "میزبان این آدرس در فهرست امن درگاه‌ها نیست."})

    @classmethod
    def ensure_all(cls):
        """Return one global platform setting per supported gateway.

        Payment gateway credentials are platform-level settings in the SaaS
        version. Older databases may still contain tenant-bound or duplicated
        gateway rows, so this method deliberately ignores tenant scoping and
        only creates/returns records with ``organization IS NULL``. Data cleanup
        and hard prevention of duplicates are handled by migration 0015.
        """
        result = []
        for code, _label in cls.GATEWAY_CHOICES:
            queryset = cls.all_objects.filter(gateway=code, organization__isnull=True).order_by("-is_default", "-is_active", "id")
            obj = queryset.first()
            created = False
            if obj is None:
                obj = cls.all_objects.create(gateway=code, organization=None)
                created = True
            before = (obj.request_url, obj.payment_url, obj.verify_url)
            obj.apply_default_endpoints()
            after = (obj.request_url, obj.payment_url, obj.verify_url)
            if created or before != after:
                obj.save()
            result.append(obj)
        return result

    @classmethod
    def active(cls):
        return cls.all_objects.filter(organization__isnull=True, is_active=True).order_by("-is_default", "gateway")

    @classmethod
    def platform_active_list(cls, gateway_codes=None):
        """Return configured platform gateways from their authoritative schema.

        Billing is a tenant app, so evaluating ``active()`` while a workshop
        schema is selected reads that workshop's local mirror.  Platform
        invoices and theft payments must instead use the settings maintained by
        the superadmin in the default operational schema.
        """
        if not getattr(settings, "ENABLE_DJANGO_TENANTS", False) or connection.vendor != "postgresql":
            queryset = cls.active()
            if gateway_codes:
                queryset = queryset.filter(gateway__in=gateway_codes)
            return [item for item in queryset if item.is_configured]

        from django.apps import apps
        from django_tenants.utils import schema_context

        public_schema = getattr(settings, "PUBLIC_SCHEMA_NAME", "public")
        with schema_context(public_schema):
            Organization = apps.get_model("saas", "Organization")
            platform_schema = (
                Organization.objects.filter(is_default=True)
                .exclude(schema_name="")
                .values_list("schema_name", flat=True)
                .first()
                or "iranfixit_default"
            )
        with schema_context(platform_schema):
            queryset = cls.active()
            if gateway_codes:
                queryset = queryset.filter(gateway__in=gateway_codes)
            rows = list(queryset)
        for row in rows:
            row._iranfixit_gateway_schema = platform_schema
        return [item for item in rows if item.is_configured]

    @classmethod
    def platform_active_one(cls, gateway_code=""):
        rows = cls.platform_active_list([gateway_code] if gateway_code else None)
        if gateway_code:
            return next((item for item in rows if item.gateway == gateway_code), None)
        return next((item for item in rows if item.is_default), rows[0] if rows else None)

    @property
    def is_configured(self):
        if self.gateway == "zarinpal":
            return bool(self.merchant_id)
        if self.gateway == "zibal":
            return bool(self.merchant_id or self.sandbox)
        if self.gateway == "sep":
            return bool(self.terminal_id)
        if self.gateway == "mellat":
            return bool(self.terminal_id and self.username and self.get_password())
        if self.gateway == "sadad":
            return bool(self.terminal_id and self.merchant_id and self.get_api_key())
        return False

    def save(self, *args, **kwargs):
        self.timeout_seconds = min(max(int(self.timeout_seconds or 20), 5), 60)
        self.apply_default_endpoints()
        for field_name in ("request_url", "payment_url", "verify_url"):
            self._validate_endpoint(getattr(self, field_name), field_name)
        super().save(*args, **kwargs)
        if self.is_default:
            type(self).objects.exclude(pk=self.pk).filter(is_default=True).update(is_default=False)

    def __str__(self):
        return self.get_gateway_display()


class PaymentTransaction(TenantOwnedModel):
    PURPOSE_CHOICES = [
        ("invoice", "پرداخت فاکتور تعمیر"),
        ("pickup_fee", "پرداخت کرایه پیک"),
        ("invoice_and_pickup", "پرداخت فاکتور و کرایه پیک"),
    ]
    STATUS_CHOICES = [
        ("created", "ایجاد شده"),
        ("pending", "در انتظار نتیجه"),
        ("paid", "پرداخت موفق"),
        ("failed", "ناموفق"),
        ("canceled", "لغو شده"),
        ("expired", "منقضی شده"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    repair = models.ForeignKey(Repair, on_delete=models.PROTECT, related_name="payment_transactions")
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, null=True, blank=True, related_name="gateway_transactions")
    customer_request = models.ForeignKey(
        "repairs.CustomerRepairRequest",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="gateway_transactions",
    )
    gateway_setting = models.ForeignKey(PaymentGatewaySetting, on_delete=models.PROTECT, related_name="transactions")
    gateway_code = models.CharField(max_length=20)
    purpose = models.CharField(max_length=20, choices=PURPOSE_CHOICES)
    amount_toman = models.DecimalField(max_digits=14, decimal_places=2)
    order_id = models.CharField(max_length=32, unique=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="created", db_index=True)
    authority = models.CharField(max_length=180, blank=True)
    token = models.CharField(max_length=300, blank=True)
    reference_id = models.CharField(max_length=180, blank=True)
    sale_reference_id = models.CharField(max_length=180, blank=True)
    card_pan = models.CharField(max_length=80, blank=True)
    request_payload = models.JSONField(default=dict, blank=True)
    response_payload = models.JSONField(default=dict, blank=True)
    callback_payload = models.JSONField(default=dict, blank=True)
    failure_message = models.CharField(max_length=500, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["repair", "purpose", "status"]),
            models.Index(fields=["gateway_code", "created_at"]),
        ]
        verbose_name = "تراکنش درگاه"
        verbose_name_plural = "تراکنش‌های درگاه"

    @property
    def amount_rial(self):
        return int(self.amount_toman * 10)

    def save(self, *args, **kwargs):
        if self.amount_toman is None or self.amount_toman <= 0:
            raise ValidationError({"amount_toman": "مبلغ تراکنش درگاه باید بیشتر از صفر باشد."})
        creating = self.pk is None
        super().save(*args, **kwargs)
        if creating and not self.order_id:
            now_part = timezone.now().strftime("%y%m%d%H%M%S")
            self.order_id = f"{now_part}{self.pk:06d}"
            super().save(update_fields=["order_id", "updated_at"])

    def __str__(self):
        return f"{self.order_id or self.public_id} - {self.get_status_display()}"


class PersonalPaymentTransaction(TenantOwnedModel):
    STATUS_CHOICES = [
        ("created", "ایجاد شده"),
        ("pending", "در انتظار نتیجه"),
        ("paid", "پرداخت موفق"),
        ("failed", "ناموفق"),
        ("canceled", "لغو شده"),
        ("expired", "منقضی شده"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    link_public_id = models.UUIDField(db_index=True)
    party = models.ForeignKey(AccountParty, on_delete=models.PROTECT, related_name="personal_payment_transactions")
    customer_name = models.CharField(max_length=180)
    customer_phone = models.CharField(max_length=20, db_index=True)
    gateway_setting = models.ForeignKey(PaymentGatewaySetting, on_delete=models.PROTECT, related_name="personal_transactions")
    gateway_code = models.CharField(max_length=20)
    amount_toman = models.DecimalField(max_digits=14, decimal_places=2)
    order_id = models.CharField(max_length=32, unique=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="created", db_index=True)
    authority = models.CharField(max_length=180, blank=True)
    token = models.CharField(max_length=300, blank=True)
    reference_id = models.CharField(max_length=180, blank=True)
    sale_reference_id = models.CharField(max_length=180, blank=True)
    card_pan = models.CharField(max_length=80, blank=True)
    request_payload = models.JSONField(default=dict, blank=True)
    response_payload = models.JSONField(default=dict, blank=True)
    callback_payload = models.JSONField(default=dict, blank=True)
    failure_message = models.CharField(max_length=500, blank=True)
    debt_before_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    debt_after_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    allocated_amount_toman = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    notification_message_id = models.CharField(max_length=180, blank=True)
    notification_error = models.CharField(max_length=500, blank=True)
    notification_claimed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    notification_sent_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["party", "status", "created_at"]),
            models.Index(fields=["gateway_code", "created_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["party", "link_public_id"],
                condition=models.Q(status__in=["created", "pending"]),
                name="billing_unique_open_personal_payment",
            ),
        ]
        verbose_name = "پرداخت شخصی بدهی"
        verbose_name_plural = "پرداخت‌های شخصی بدهی"

    @property
    def amount_rial(self):
        return int(self.amount_toman * 10)

    def get_purpose_display(self):
        return "بدهی مشتری"

    def save(self, *args, **kwargs):
        if self.amount_toman is None or self.amount_toman <= 0:
            raise ValidationError({"amount_toman": "مبلغ پرداخت شخصی باید بیشتر از صفر باشد."})
        creating = self.pk is None
        super().save(*args, **kwargs)
        if creating and not self.order_id:
            now_part = timezone.now().strftime("%y%m%d%H%M%S")
            self.order_id = f"P{now_part}{self.pk:06d}"
            super().save(update_fields=["order_id", "updated_at"])

    def __str__(self):
        return f"{self.order_id or self.public_id} - {self.customer_phone}"
