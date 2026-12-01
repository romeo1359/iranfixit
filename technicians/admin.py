from django.contrib import admin

from .models import Technician


@admin.register(Technician)
class TechnicianAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "status", "employment_type", "settlement_method", "commission_percent", "default_fee", "monthly_salary")
    search_fields = ("name", "phone", "skills", "national_id", "email")
    list_filter = ("status", "employment_type", "settlement_method")
    readonly_fields = ("created_at", "updated_at")
