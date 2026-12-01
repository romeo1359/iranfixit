import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billing", "0029_inventory_returns_recurring_expenses"), ("repairs", "0088_inventory_ledger_integrity")]
    operations = [
        migrations.AddField(model_name="inventorymovement", name="color", field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name="inventorypart", name="color_stock", field=models.JSONField(blank=True, default=dict, help_text="موجودی به تفکیک رنگ")),
        migrations.AddField(model_name="inventoryreturn", name="disposition", field=models.CharField(blank=True, choices=[("", "در انتظار تعیین تکلیف"), ("restock", "بازگشت به موجودی قابل فروش"), ("scrap", "انتقال به ضایعات و ثبت زیان")], db_index=True, max_length=20)),
        migrations.AddField(model_name="inventoryreturn", name="flow_type", field=models.CharField(choices=[("purchase", "مرجوعی خرید به تأمین‌کننده"), ("sale", "مرجوعی فروش از مشتری")], db_index=True, default="purchase", max_length=20)),
        migrations.AddField(model_name="inventoryreturn", name="loss_amount", field=models.DecimalField(decimal_places=2, default=0, max_digits=16)),
        migrations.AddField(model_name="inventoryreturn", name="return_invoice", field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="inventory_return_case", to="billing.inventoryinvoice")),
        migrations.AlterField(model_name="inventorymovement", name="kind", field=models.CharField(choices=[("in", "خرید قطعه"), ("out", "فروش قطعه"), ("use", "مصرف برای تعمیر"), ("return", "برگشت به انبار"), ("return_supplier", "مرجوع به تأمین‌کننده"), ("replacement_in", "دریافت قطعه جایگزین"), ("adjust", "اصلاح موجودی"), ("scrap", "انتقال به ضایعات")], max_length=20)),
    ]
