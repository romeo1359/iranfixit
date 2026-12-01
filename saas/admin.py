from django.contrib import admin

from .models import AccountProfile, AuctionValuationAssignment, Domain, MasterItemAdoption, Organization, OrganizationMembership, PlanModule, PlatformAuditLog, PlatformBrandingSetting, PlatformHomeHero, PlatformCatalogItem, PlatformFeatureSetting, PlatformSiteStatusSetting, PlatformImeiIdentity, PlatformNewsItem, PlatformRepairObservation, PlatformTacIdentity, ProductModule, ReferralSignupReward, Subscription, SubscriptionPlan, OrganizationModuleSubscription, PlatformAdvertisement, PlatformAdvertisementClick, SaasPurchaseInvoice, SaasPurchaseInvoiceItem, WebPushSubscription


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("name", "schema_name", "organization_type", "status", "owner", "phone", "is_default", "created_at")
    list_filter = ("organization_type", "status", "is_default")
    search_fields = ("name", "schema_name", "phone", "owner__username", "license_number")


@admin.register(AccountProfile)
class AccountProfileAdmin(admin.ModelAdmin):
    list_display = ("full_name", "phone", "public_role", "status", "organization_name", "can_view_private_inventory_prices", "created_at")
    list_filter = ("public_role", "status", "province", "can_view_private_inventory_prices")
    search_fields = ("user__first_name", "user__last_name", "phone", "national_code", "organization_name")


@admin.register(PlatformCatalogItem)
class PlatformCatalogItemAdmin(admin.ModelAdmin):
    list_display = ("name", "item_type", "canonical_key", "parent", "code", "category", "is_active")
    list_filter = ("item_type", "is_active", "part_quality")
    search_fields = ("name", "normalized_name", "canonical_key", "code", "category", "compatible_brands", "compatible_models")


@admin.register(PlatformRepairObservation)
class PlatformRepairObservationAdmin(admin.ModelAdmin):
    list_display = (
        "organization", "canonical_model", "canonical_issue", "gross_price",
        "part_quality", "is_eligible", "occurred_at",
    )
    list_filter = ("is_eligible", "part_quality", "repair_status", "repair_result", "province", "city")
    search_fields = ("observation_key", "tenant_schema", "canonical_model__canonical_key", "canonical_issue__canonical_key")
    readonly_fields = tuple(field.name for field in PlatformRepairObservation._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PlatformTacIdentity)
class PlatformTacIdentityAdmin(admin.ModelAdmin):
    list_display = ("tac", "model_item", "source", "lookup_count", "last_seen_at")
    list_filter = ("source", "model_item__parent_name")
    search_fields = ("tac", "sample_imei", "technical_model", "model_item__name", "model_item__parent_name")


@admin.register(PlatformImeiIdentity)
class PlatformImeiIdentityAdmin(admin.ModelAdmin):
    list_display = ("imei", "tac", "model_item", "source", "last_organization", "last_seen_at")
    list_filter = ("source", "model_item__parent_name")
    search_fields = ("imei", "tac__tac", "model_item__name", "model_item__parent_name")


@admin.register(MasterItemAdoption)
class MasterItemAdoptionAdmin(admin.ModelAdmin):
    list_display = ("master_item", "organization", "is_active", "selected_by", "last_selected_at")
    list_filter = ("is_active",)
    search_fields = ("master_item__name", "master_item__code", "organization__name")
    readonly_fields = ("first_selected_at", "last_selected_at")


@admin.register(OrganizationMembership)
class OrganizationMembershipAdmin(admin.ModelAdmin):
    list_display = ("organization", "user", "role", "status", "is_internal_account", "is_primary")
    list_filter = ("role", "status", "is_internal_account")
    search_fields = ("organization__name", "user__username", "user__first_name", "user__last_name")


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "period", "price_toman", "max_internal_users", "max_repairs_per_month", "is_active")
    list_filter = ("period", "is_active")


@admin.register(ProductModule)
class ProductModuleAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "category", "monthly_price_toman", "is_core", "is_active", "sort_order")
    list_filter = ("category", "is_core", "is_active")
    search_fields = ("name", "code", "description")


@admin.register(PlanModule)
class PlanModuleAdmin(admin.ModelAdmin):
    list_display = ("plan", "module", "included", "quota_label", "sort_order")
    list_filter = ("included", "plan")


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("organization", "plan", "status", "starts_at", "ends_at", "amount_toman")
    list_filter = ("status", "plan")


@admin.register(PlatformAuditLog)
class PlatformAuditLogAdmin(admin.ModelAdmin):
    list_display = ("action", "actor", "organization", "target_user", "created_at")
    list_filter = ("action", "created_at")
    search_fields = ("description", "organization__name", "actor__username", "target_user__username")
    readonly_fields = ("actor", "action", "organization", "target_user", "description", "ip_address", "metadata", "created_at")


@admin.register(OrganizationModuleSubscription)
class OrganizationModuleSubscriptionAdmin(admin.ModelAdmin):
    list_display = ("organization", "module", "status", "amount_toman", "starts_at", "ends_at")
    list_filter = ("status", "module")
    search_fields = ("organization__name", "module__name")


@admin.register(PlatformAdvertisement)
class PlatformAdvertisementAdmin(admin.ModelAdmin):
    list_display = ("title", "target", "display_page", "dismiss_after_seconds", "is_active", "priority", "starts_at", "ends_at")
    list_filter = ("target", "display_page", "is_active")
    search_fields = ("title", "body")


@admin.register(PlatformAdvertisementClick)
class PlatformAdvertisementClickAdmin(admin.ModelAdmin):
    list_display = ("advertisement", "organization", "province", "city", "daypart", "hour", "created_at")
    list_filter = ("daypart", "target", "display_page", "province", "created_at")
    search_fields = ("advertisement__title", "organization__name", "city", "province", "url")
    readonly_fields = ("advertisement", "user", "organization", "target", "display_page", "province", "city", "hour", "daypart", "url", "ip_address", "user_agent", "created_at")


@admin.register(SaasPurchaseInvoice)
class SaasPurchaseInvoiceAdmin(admin.ModelAdmin):
    list_display = ("organization", "title", "kind", "amount_toman", "status", "gateway_code", "created_at")
    list_filter = ("kind", "status", "gateway_code")
    search_fields = ("organization__name", "title", "tracking_code")


@admin.register(Domain)
class DomainAdmin(admin.ModelAdmin):
    list_display = ("domain", "tenant", "is_primary")
    list_filter = ("is_primary",)
    search_fields = ("domain", "tenant__name", "tenant__schema_name")


@admin.register(PlatformBrandingSetting)
class PlatformBrandingSettingAdmin(admin.ModelAdmin):
    list_display = ("id", "favicon", "updated_at")
    readonly_fields = ("updated_at",)


@admin.register(PlatformHomeHero)
class PlatformHomeHeroAdmin(admin.ModelAdmin):
    list_display = ("title", "is_active", "sort_order", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("title", "eyebrow", "description")
    ordering = ("sort_order", "id")


@admin.register(PlatformFeatureSetting)
class PlatformFeatureSettingAdmin(admin.ModelAdmin):
    list_display = ("part_chat_enabled", "updated_at")
    readonly_fields = ("updated_at",)


@admin.register(PlatformSiteStatusSetting)
class PlatformSiteStatusSettingAdmin(admin.ModelAdmin):
    list_display = ("mode", "title", "updated_by", "updated_at")
    readonly_fields = ("updated_at",)


@admin.register(PlatformNewsItem)
class PlatformNewsItemAdmin(admin.ModelAdmin):
    list_display = ("title", "source_type", "source_name", "is_active", "is_pinned", "published_at", "expires_at")
    list_filter = ("source_type", "is_active", "is_pinned")
    search_fields = ("title", "summary", "source_name", "source_url")
    readonly_fields = ("created_at", "updated_at")


@admin.register(SaasPurchaseInvoiceItem)
class SaasPurchaseInvoiceItemAdmin(admin.ModelAdmin):
    list_display = ("invoice", "module", "quantity", "amount_toman", "created_at")
    list_select_related = ("invoice", "module")


@admin.register(ReferralSignupReward)
class ReferralSignupRewardAdmin(admin.ModelAdmin):
    list_display = ("referrer", "referred_profile", "reward_toman", "created_at")
    list_select_related = ("referrer", "referred_profile", "referred_profile__user")
    search_fields = ("referrer__username", "referred_profile__user__username", "referred_profile__phone")
    readonly_fields = tuple(field.name for field in ReferralSignupReward._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(WebPushSubscription)
class WebPushSubscriptionAdmin(admin.ModelAdmin):
    list_display = ("user", "organization", "is_active", "failure_count", "last_success_at", "updated_at")
    list_filter = ("is_active", "organization")
    search_fields = ("user__username", "user__first_name", "user__last_name", "endpoint")
    readonly_fields = ("endpoint", "p256dh", "auth", "user_agent", "created_at", "updated_at", "last_success_at", "last_failure_at")


@admin.register(AuctionValuationAssignment)
class AuctionValuationAssignmentAdmin(admin.ModelAdmin):
    list_display = ("auction_public_id", "assigned_organization", "city_match", "status", "quoted_price", "responded_at")
    list_filter = ("status", "city_match", "assigned_organization")
    search_fields = ("auction_public_id", "assigned_organization__name", "condition_note")
    readonly_fields = ("public_id", "auction_public_id", "auction_schema_name", "device_snapshot", "created_at", "updated_at")
