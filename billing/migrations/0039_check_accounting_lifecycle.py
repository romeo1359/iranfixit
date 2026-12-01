from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("billing", "0038_alter_accountparty_kind")]

    operations = [
        migrations.AlterField(
            model_name="financialtransaction",
            name="kind",
            field=models.CharField(
                choices=[
                    ("receipt", "دریافت"),
                    ("payment", "پرداخت"),
                    ("expense", "هزینه"),
                    ("petty_in", "شارژ تنخواه"),
                    ("petty_out", "خرج از تنخواه"),
                    ("party_debt", "بدهکار شدن طرف حساب"),
                    ("party_credit", "بستانکار شدن / بازگشت بدهی طرف حساب"),
                    ("purchase", "خرید قطعه"),
                    ("sale", "فروش قطعه"),
                    ("sale_return", "مرجوعی فروش / زیان"),
                ],
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="financialtransaction",
            name="amount",
            field=models.DecimalField(decimal_places=2, max_digits=18),
        ),
        migrations.AlterField(
            model_name="check",
            name="amount",
            field=models.DecimalField(decimal_places=2, max_digits=18),
        ),
        migrations.AddField(
            model_name="check",
            name="origin_transaction",
            field=models.ForeignKey(blank=True, help_text="سند اولیه دریافت یا صدور چک.", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="checks_as_origin_transaction", to="billing.financialtransaction"),
        ),
        migrations.AddField(
            model_name="check",
            name="transfer_transaction",
            field=models.ForeignKey(blank=True, help_text="سند واگذاری چک دریافتی به طرف حساب دیگر.", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="checks_as_transfer_transaction", to="billing.financialtransaction"),
        ),
        migrations.AddField(
            model_name="check",
            name="clear_transaction",
            field=models.ForeignKey(blank=True, help_text="سند ورود/خروج بانکی در زمان وصول یا پاس شدن چک.", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="checks_as_clear_transaction", to="billing.financialtransaction"),
        ),
        migrations.AddField(
            model_name="check",
            name="bounce_counterparty_transaction",
            field=models.ForeignKey(blank=True, help_text="سند برگشت اثر واگذاری/صدور چک روی طرف حساب مقابل.", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="checks_as_bounce_counterparty_transaction", to="billing.financialtransaction"),
        ),
    ]
