from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("saas", "0025_normalize_subscription_terms")]
    operations = [
        migrations.AlterField(
            model_name="saaspurchaseinvoice",
            name="kind",
            field=models.CharField(
                choices=[
                    ("module", "خرید ماژول"),
                    ("module_bundle", "خرید چند ماژول"),
                    ("annual_panel", "ارتقای پنل سالانه"),
                    ("sms_topup", "شارژ پیامک"),
                ],
                db_index=True,
                default="module",
                max_length=20,
            ),
        ),
        migrations.CreateModel(
            name="SaasPurchaseInvoiceItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=180)),
                ("unit_price_toman", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("quantity", models.PositiveSmallIntegerField(default=1)),
                ("amount_toman", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("invoice", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="items", to="saas.saaspurchaseinvoice")),
                ("module", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="purchase_invoice_items", to="saas.productmodule")),
            ],
            options={"ordering": ["id"], "verbose_name": "ردیف فاکتور SaaS", "verbose_name_plural": "ردیف‌های فاکتور SaaS"},
        ),
        migrations.AddConstraint(
            model_name="saaspurchaseinvoiceitem",
            constraint=models.UniqueConstraint(fields=("invoice", "module"), name="saas_invoice_item_unique_module"),
        ),
    ]
