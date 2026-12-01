from django.contrib import admin
from .models import AuctionBid, AuctionItem, CustomerRepairRequest, InventoryCategory, InventoryMovement, InventoryPart, InventoryReturn, IranCity, IranProvince, PartOffer, PartRequest, PartSeller, PersonProfile, Repair, RepairAttachment, RepairFinancialSetting, RepairIssueCost, RepairNotification, RepairWarranty, SmsProviderSetting, SmsTemplate, WarrantyClaim, WarrantyPlan, WorkshopProfile
from .templatetags.jalali import jalali_datetime

def next_status(obj):
    flow = ["received","checking","repairing","outsourced","done","delivered"]
    if obj.status in flow:
        i = flow.index(obj.status)
        if i+1 < len(flow):
            return flow[i+1]
    return obj.status

@admin.action(description="Next Step")
def move_next(modeladmin, request, queryset):
    for o in queryset:
        o.status = next_status(o)
        o.save()

@admin.register(Repair)
class RepairAdmin(admin.ModelAdmin):
    list_display = ("id","device","status","repair_result","created_at_jalali")
    list_filter = ("status", "repair_result")
    actions = [move_next]

    @admin.display(description="تاریخ ایجاد")
    def created_at_jalali(self, obj):
        return jalali_datetime(obj.created_at)


@admin.register(RepairAttachment)
class RepairAttachmentAdmin(admin.ModelAdmin):
    list_display = ("repair", "kind", "title", "is_approved", "uploaded_at")
    list_filter = ("kind", "is_approved")
    search_fields = ("repair__code", "title", "note")
    actions = ["approve_attachments"]

    @admin.action(description="تأیید نمایش پیوست‌های انتخاب‌شده")
    def approve_attachments(self, request, queryset):
        from django.utils import timezone

        queryset.update(is_approved=True, approved_by=request.user, approved_at=timezone.now())


@admin.register(RepairIssueCost)
class RepairIssueCostAdmin(admin.ModelAdmin):
    list_display = ("repair", "title", "part_quality", "payment_method", "technician", "is_done")
    list_filter = ("part_quality", "payment_method", "is_done")
    search_fields = ("repair__code", "title", "part_name", "seller")


@admin.register(PartSeller)
class PartSellerAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "user", "province", "city", "is_active", "created_at_jalali")
    list_filter = ("is_active", "province", "city")
    search_fields = ("name", "phone", "province", "city", "address", "note")

    @admin.display(description="تاریخ ایجاد")
    def created_at_jalali(self, obj):
        return jalali_datetime(obj.created_at)


@admin.register(PartRequest)
class PartRequestAdmin(admin.ModelAdmin):
    list_display = ("repair", "part_name", "quantity", "quality", "urgency", "status", "created_at")
    list_filter = ("status", "quality", "urgency")
    search_fields = ("repair__code", "part_name", "device_brand", "device_model", "note")


@admin.register(PartOffer)
class PartOfferAdmin(admin.ModelAdmin):
    list_display = ("part_request", "seller", "unit_price", "quantity_available", "status", "updated_at")
    list_filter = ("status", "quality")
    search_fields = ("part_request__part_name", "part_request__repair__code", "seller__name", "manufacturer", "part_model")


@admin.register(RepairFinancialSetting)
class RepairFinancialSettingAdmin(admin.ModelAdmin):
    list_display = ("part_profit_mode", "default_part_profit_percent", "updated_at_jalali")

    @admin.display(description="آخرین بروزرسانی")
    def updated_at_jalali(self, obj):
        return jalali_datetime(obj.updated_at)


@admin.register(RepairNotification)
class RepairNotificationAdmin(admin.ModelAdmin):
    list_display = ("repair", "kind", "recipient", "is_sent", "created_at_jalali")
    list_filter = ("kind", "is_sent")
    search_fields = ("repair__code", "recipient", "message")

    @admin.display(description="تاریخ ایجاد")
    def created_at_jalali(self, obj):
        return jalali_datetime(obj.created_at)


@admin.register(CustomerRepairRequest)
class CustomerRepairRequestAdmin(admin.ModelAdmin):
    list_display = ("repair", "payment_method", "courier_requested", "pickup_date", "pickup_time", "pickup_eta_minutes", "courier_dispatched_at", "discount_code", "updated_at_jalali")
    list_filter = ("payment_method", "courier_requested")
    search_fields = ("repair__code", "discount_code", "note", "pickup_address")

    @admin.display(description="آخرین بروزرسانی")
    def updated_at_jalali(self, obj):
        return jalali_datetime(obj.updated_at)


@admin.register(WorkshopProfile)
class WorkshopProfileAdmin(admin.ModelAdmin):
    list_display = ("name", "owner_name", "mobile", "city", "sms_credit_balance", "panel_expires_at", "updated_at")
    search_fields = ("name", "owner_name", "mobile", "phone", "city", "license_number", "national_id")


@admin.register(PersonProfile)
class PersonProfileAdmin(admin.ModelAdmin):
    list_display = ("full_name", "kind", "role_title", "phone", "access_level", "is_active")
    list_filter = ("kind", "access_level", "is_active")
    search_fields = ("name", "family_name", "phone", "national_id", "role_title")


@admin.register(IranProvince)
class IranProvinceAdmin(admin.ModelAdmin):
    list_display = ("name", "sort_order")
    search_fields = ("name",)
    ordering = ("sort_order", "name")


@admin.register(IranCity)
class IranCityAdmin(admin.ModelAdmin):
    list_display = ("name", "province")
    list_filter = ("province",)
    search_fields = ("name", "province__name")

from .models import RepairIssueCategory, RepairIssueOption, OnlineRepairLead, OtpChallenge, PublicRegistrationRequest
admin.site.register(RepairIssueCategory)
admin.site.register(RepairIssueOption)
admin.site.register(OnlineRepairLead)


@admin.register(InventoryCategory)
class InventoryCategoryAdmin(admin.ModelAdmin):
    list_display = ("title", "is_active", "created_at")
    search_fields = ("title",)


@admin.register(InventoryPart)
class InventoryPartAdmin(admin.ModelAdmin):
    list_display = ("name", "sku", "category_title", "quality", "quantity", "min_stock", "is_active")
    list_filter = ("is_active", "master_item__part_quality", "master_item__category")
    search_fields = ("master_item__name", "master_item__code", "master_item__compatible_brands", "master_item__compatible_models", "legacy_name")
    list_select_related = ("master_item", "legacy_category")


@admin.register(InventoryMovement)
class InventoryMovementAdmin(admin.ModelAdmin):
    list_display = ("part", "kind", "quantity", "repair", "created_at")
    list_filter = ("kind",)
    search_fields = ("part__legacy_name", "part__master_item__name", "repair__code", "note")


@admin.register(InventoryReturn)
class InventoryReturnAdmin(admin.ModelAdmin):
    list_display = ("id", "part", "seller_name", "quantity", "reason", "status", "resolution", "requested_at")
    list_filter = ("status", "resolution", "reason")
    search_fields = ("part__legacy_name", "part__master_item__name", "supplier_party__name", "marketplace_offer__seller__name", "reason_note")


@admin.register(WarrantyPlan)
class WarrantyPlanAdmin(admin.ModelAdmin):
    list_display = ("title", "duration_days", "coverage_kind", "is_default", "is_active")
    list_filter = ("coverage_kind", "is_default", "is_active")
    search_fields = ("title", "terms", "exclusions")


@admin.register(RepairWarranty)
class RepairWarrantyAdmin(admin.ModelAdmin):
    list_display = ("code", "repair", "plan", "status", "start_date", "end_date")
    list_filter = ("status", "plan")
    search_fields = ("code", "repair__code", "repair__device__customer__name", "repair__device__customer__phone")


@admin.register(WarrantyClaim)
class WarrantyClaimAdmin(admin.ModelAdmin):
    list_display = ("warranty", "status", "covered_amount", "received_at", "resolved_at")
    list_filter = ("status",)
    search_fields = ("warranty__code", "customer_issue", "inspection_result", "resolution")


@admin.register(SmsProviderSetting)
class SmsProviderSettingAdmin(admin.ModelAdmin):
    list_display = ("provider", "sender_number", "dry_run", "last_connection_status", "last_credit_balance", "last_credit_unit", "updated_at")
    readonly_fields = ("last_credit_checked_at", "last_connection_status", "last_error")


@admin.register(SmsTemplate)
class SmsTemplateAdmin(admin.ModelAdmin):
    list_display = ("code", "title", "is_active", "send_automatically", "updated_at")
    list_filter = ("is_active", "send_automatically")
    search_fields = ("code", "title", "body")


@admin.register(OtpChallenge)
class OtpChallengeAdmin(admin.ModelAdmin):
    list_display = ("phone", "purpose", "verified_at", "consumed_at", "expires_at", "attempts", "created_at")
    list_filter = ("purpose", "verified_at", "consumed_at")
    search_fields = ("phone", "provider_message_id")
    readonly_fields = ("token", "code_hash", "created_at")


@admin.register(AuctionItem)
class AuctionItemAdmin(admin.ModelAdmin):
    list_display = ("title", "status", "source_type", "base_price", "current_bid", "bidder_name", "updated_at")
    list_filter = ("status", "source_type")
    search_fields = ("title", "description", "bidder_name", "bidder_phone", "winner_name", "winner_phone")


@admin.register(AuctionBid)
class AuctionBidAdmin(admin.ModelAdmin):
    list_display = ("auction", "bidder_name", "bidder_phone", "amount", "is_accepted", "created_at")
    list_filter = ("is_accepted", "created_at")
    search_fields = ("auction__title", "bidder_name", "bidder_phone", "note")
    readonly_fields = ("ip_address", "user_agent", "created_at")


@admin.register(PublicRegistrationRequest)
class PublicRegistrationRequestAdmin(admin.ModelAdmin):
    list_display = ("full_name", "phone", "user_type", "province", "city", "workshop_name", "has_license", "status", "created_at")
    list_filter = ("user_type", "status", "has_license", "province")
    search_fields = ("first_name", "last_name", "phone", "national_code", "email", "workshop_name", "telegram_id")
    readonly_fields = ("created_at",)
