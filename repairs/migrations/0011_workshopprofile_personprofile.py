# Generated for IranFixit UI/workshop upgrade

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0010_customerrepairrequest_courier_dispatched_at_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="WorkshopProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(default="ایران فیکس", max_length=180)),
                ("brand_name", models.CharField(blank=True, max_length=180)),
                ("owner_name", models.CharField(blank=True, max_length=160)),
                ("national_id", models.CharField(blank=True, max_length=20)),
                ("economic_code", models.CharField(blank=True, max_length=40)),
                ("license_number", models.CharField(blank=True, max_length=80)),
                ("mobile", models.CharField(blank=True, max_length=30)),
                ("phone", models.CharField(blank=True, max_length=30)),
                ("support_phone", models.CharField(blank=True, max_length=30)),
                ("email", models.EmailField(blank=True, max_length=254)),
                ("website", models.CharField(blank=True, max_length=160)),
                ("province", models.CharField(blank=True, max_length=80)),
                ("city", models.CharField(blank=True, max_length=80)),
                ("address", models.TextField(blank=True)),
                ("postal_code", models.CharField(blank=True, max_length=20)),
                ("map_link", models.CharField(blank=True, max_length=500)),
                ("working_hours", models.CharField(blank=True, max_length=220)),
                ("warranty_terms", models.TextField(blank=True)),
                ("invoice_footer", models.TextField(blank=True)),
                ("default_delivery_note", models.TextField(blank=True)),
                ("courier_enabled", models.BooleanField(default=True)),
                ("courier_fee", models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.CreateModel(
            name="PersonProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=120)),
                ("family_name", models.CharField(blank=True, max_length=120)),
                ("kind", models.CharField(choices=[("owner", "مالک"), ("manager", "مدیر"), ("reception", "پذیرش"), ("accountant", "مالی"), ("technician", "تعمیرکار"), ("courier", "پیک"), ("customer", "مشتری"), ("colleague", "همکار"), ("supplier", "تامین‌کننده"), ("other", "سایر")], default="other", max_length=20)),
                ("role_title", models.CharField(blank=True, max_length=120)),
                ("national_id", models.CharField(blank=True, max_length=20)),
                ("phone", models.CharField(blank=True, max_length=30)),
                ("second_phone", models.CharField(blank=True, max_length=30)),
                ("email", models.EmailField(blank=True, max_length=254)),
                ("address", models.TextField(blank=True)),
                ("bank_card", models.CharField(blank=True, max_length=40)),
                ("access_level", models.CharField(choices=[("none", "بدون دسترسی"), ("operator", "اپراتور"), ("finance", "مالی"), ("manager", "مدیر"), ("admin", "مدیر کل")], default="none", max_length=20)),
                ("is_active", models.BooleanField(default=True)),
                ("note", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["kind", "name", "family_name"]},
        ),
    ]
