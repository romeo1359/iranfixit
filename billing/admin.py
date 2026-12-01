from django.contrib import admin

from .models import (
    AccountParty,
    BankAccount,
    CardReader,
    CashBox,
    CashBoxReconciliation,
    Check,
    CheckBook,
    ExpenseCategory,
    FinancialTransaction,
    FiscalYear,
    Invoice,
    InventoryInvoice,
    InventoryInvoiceLine,
    IranianBank,
    PaymentGatewaySetting,
    PaymentTransaction,
    PettyCashFund,
)


@admin.register(PaymentGatewaySetting)
class PaymentGatewaySettingAdmin(admin.ModelAdmin):
    list_display = ("gateway", "is_active", "is_default", "sandbox", "configuration_status", "updated_at")
    list_filter = ("is_active", "is_default", "sandbox")
    readonly_fields = ("password_encrypted", "api_key_encrypted", "updated_at")
    search_fields = ("gateway", "merchant_id", "terminal_id", "username")

    @admin.display(description="وضعیت اطلاعات", boolean=True)
    def configuration_status(self, obj):
        return obj.is_configured


@admin.register(PaymentTransaction)
class PaymentTransactionAdmin(admin.ModelAdmin):
    list_display = ("order_id", "repair", "gateway_code", "purpose", "amount_toman", "status", "created_at")
    list_filter = ("gateway_code", "purpose", "status", "created_at")
    search_fields = ("order_id", "repair__code", "reference_id", "sale_reference_id", "token")
    date_hierarchy = "created_at"
    readonly_fields = (
        "public_id", "order_id", "request_payload", "response_payload", "callback_payload",
        "paid_at", "verified_at", "created_at", "updated_at",
    )


admin.site.register(Invoice)
admin.site.register(InventoryInvoice)
admin.site.register(InventoryInvoiceLine)
admin.site.register(IranianBank)
admin.site.register(BankAccount)
admin.site.register(CardReader)
admin.site.register(CashBox)
admin.site.register(CashBoxReconciliation)
admin.site.register(AccountParty)
admin.site.register(ExpenseCategory)
admin.site.register(PettyCashFund)
admin.site.register(FinancialTransaction)
admin.site.register(FiscalYear)
admin.site.register(CheckBook)
admin.site.register(Check)
