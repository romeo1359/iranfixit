from django.contrib import admin
from .models import Device, ImeiReport, TacDeviceIdentity

@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ("brand", "model", "marketing_name", "imei", "tac", "customer")
    search_fields = ("brand", "model", "marketing_name", "technical_model", "imei", "tac", "customer__name", "customer__phone")
    list_filter = ("brand",)


@admin.register(ImeiReport)
class ImeiReportAdmin(admin.ModelAdmin):
    list_display = ("imei", "report_type", "title", "workshop_contact_visible", "is_active", "created_at")
    list_filter = ("report_type", "workshop_contact_visible", "is_active")
    search_fields = ("imei", "title", "description", "reporter_name", "reporter_phone")


@admin.register(TacDeviceIdentity)
class TacDeviceIdentityAdmin(admin.ModelAdmin):
    list_display = ("tac", "brand", "technical_model", "marketing_name", "source", "lookup_count", "last_seen_at")
    list_filter = ("source", "brand")
    search_fields = ("tac", "brand", "technical_model", "marketing_name")
