import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billing", "0028_inventoryinvoice_inventoryinvoiceline_and_more")]
    operations = [
        migrations.AddField(model_name="expensecategory", name="is_recurring_monthly", field=models.BooleanField(db_index=True, default=False)),
        migrations.AddField(model_name="expensecategory", name="recurring_amount", field=models.DecimalField(decimal_places=2, default=0, max_digits=14)),
        migrations.AddField(model_name="expensecategory", name="recurring_day", field=models.PositiveSmallIntegerField(default=1, help_text="روز سررسید ماه از ۱ تا ۲۸")),
        migrations.AddField(model_name="inventoryinvoiceline", name="color_breakdown", field=models.JSONField(blank=True, default=dict, help_text="تعداد خرید/فروش به تفکیک رنگ")),
        migrations.AddField(model_name="inventoryinvoiceline", name="source_line", field=models.ForeignKey(blank=True, help_text="ردیف فاکتور مبدا برای سند مرجوعی", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="derived_return_lines", to="billing.inventoryinvoiceline")),
        migrations.AlterField(model_name="financialtransaction", name="kind", field=models.CharField(choices=[("receipt", "دریافت"), ("payment", "پرداخت"), ("expense", "هزینه"), ("petty_in", "شارژ تنخواه"), ("petty_out", "خرج از تنخواه"), ("party_debt", "بدهکار شدن طرف حساب"), ("purchase", "خرید قطعه"), ("sale", "فروش قطعه"), ("sale_return", "مرجوعی فروش / زیان")], max_length=20)),
        migrations.AlterField(model_name="inventoryinvoice", name="document_type", field=models.CharField(choices=[("purchase", "فاکتور خرید انبار"), ("sale", "فاکتور فروش انبار"), ("purchase_return", "فاکتور مرجوعی خرید"), ("sale_return", "فاکتور مرجوعی فروش")], db_index=True, max_length=20)),
    ]
