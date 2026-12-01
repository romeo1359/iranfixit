from django.contrib import admin

from .models import Customer


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "shop_name", "status", "source", "gender", "is_colleague", "credit_limit")
    search_fields = ("name", "phone", "shop_name", "national_id", "email", "tags")
    list_filter = ("status", "source", "gender", "is_colleague")
    readonly_fields = ("created_at", "updated_at")
