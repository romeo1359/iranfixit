import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0028_inventoryinvoice_inventoryinvoiceline_and_more"),
        ("repairs", "0086_theft_payment_renewal"),
        ("saas", "0049_announcements_and_theft_renewal"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryReturn",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("quantity", models.DecimalField(decimal_places=2, max_digits=12)),
                ("amount", models.DecimalField(decimal_places=2, default=0, max_digits=16)),
                ("reason", models.CharField(choices=[("defective", "قطعه معیوب است"), ("incompatible", "با دستگاه سازگار نیست"), ("wrong_item", "قطعه اشتباه ارسال شده"), ("damaged", "آسیب‌دیده تحویل شده"), ("quality", "کیفیت با سفارش مطابقت ندارد"), ("other", "سایر")], default="defective", max_length=30)),
                ("reason_note", models.TextField(blank=True)),
                ("status", models.CharField(choices=[("requested", "درخواست مرجوعی ثبت شد"), ("reviewing", "در حال بررسی تأمین‌کننده"), ("approved", "مرجوعی تأیید شد"), ("rejected", "مرجوعی رد شد"), ("replacement_sent", "قطعه جایگزین ارسال شد"), ("refunded", "وجه برگشت داده شد"), ("completed", "تعیین تکلیف و بسته شد")], db_index=True, default="requested", max_length=30)),
                ("resolution", models.CharField(blank=True, choices=[("", "هنوز تعیین نشده"), ("refund", "استرداد وجه"), ("replacement", "ارسال قطعه جایگزین"), ("repair", "اصلاح یا تعمیر قطعه"), ("return_to_stock", "بازگشت قطعه به موجودی"), ("rejected", "رد درخواست")], max_length=30)),
                ("supplier_note", models.TextField(blank=True)),
                ("workshop_note", models.TextField(blank=True)),
                ("stock_removed", models.BooleanField(default=False)),
                ("stock_restored", models.BooleanField(default=False)),
                ("requested_at", models.DateTimeField(auto_now_add=True)),
                ("resolved_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("marketplace_offer", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="return_case", to="repairs.partoffer")),
                ("organization", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="%(app_label)s_%(class)s_records", to="saas.organization")),
                ("part", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="return_cases", to="repairs.inventorypart")),
                ("requested_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="requested_inventory_returns", to=settings.AUTH_USER_MODEL)),
                ("resolved_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="resolved_inventory_returns", to=settings.AUTH_USER_MODEL)),
                ("source_invoice_line", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="return_cases", to="billing.inventoryinvoiceline")),
                ("supplier_party", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="inventory_returns", to="billing.accountparty")),
            ],
            options={"verbose_name": "مرجوعی قطعه", "verbose_name_plural": "مرجوعی‌های قطعات", "ordering": ["-requested_at", "-id"]},
        ),
        migrations.AddField(
            model_name="inventorymovement",
            name="inventory_invoice",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="movements", to="billing.inventoryinvoice"),
        ),
        migrations.AlterField(
            model_name="inventorymovement",
            name="kind",
            field=models.CharField(choices=[("in", "خرید قطعه"), ("out", "فروش قطعه"), ("use", "مصرف برای تعمیر"), ("return", "برگشت به انبار"), ("return_supplier", "مرجوع به تأمین‌کننده"), ("replacement_in", "دریافت قطعه جایگزین"), ("adjust", "اصلاح موجودی")], max_length=20),
        ),
    ]
