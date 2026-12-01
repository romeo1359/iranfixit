from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("billing", "0016_fiscal_year_and_transaction_date"), ("saas", "0027_platform_ad_image_and_test_plan")]

    operations = [
        migrations.CreateModel(
            name="CardReader",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=120)),
                ("terminal_code", models.CharField(blank=True, max_length=80)),
                ("is_default", models.BooleanField(db_index=True, default=False)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("bank", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="card_readers", to="billing.bankaccount")),
                ("organization", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="billing_cardreader_records", to="saas.organization")),
            ],
            options={"verbose_name": "کارت‌خوان", "verbose_name_plural": "کارت‌خوان‌ها", "ordering": ["-is_default", "name"]},
        ),
        migrations.AddField(
            model_name="financialtransaction",
            name="card_reader",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="transactions", to="billing.cardreader"),
        ),
        migrations.AddConstraint(model_name="cardreader", constraint=models.UniqueConstraint(fields=("organization", "name"), name="billing_org_card_reader_name_unique")),
        migrations.AddConstraint(model_name="cardreader", constraint=models.UniqueConstraint(condition=models.Q(("is_default", True)), fields=("organization",), name="billing_org_default_card_reader_unique")),
    ]
