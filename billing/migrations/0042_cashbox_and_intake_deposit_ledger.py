from decimal import Decimal

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.utils import timezone


CASH_IN = {"receipt", "sale", "cash_withdrawal"}
CASH_OUT = {"payment", "expense", "purchase", "sale_return", "cash_deposit"}
LEGACY_CASH_KINDS = {"receipt", "payment", "expense", "purchase", "sale", "sale_return"}


def backfill_default_cashboxes(apps, schema_editor):
    """Attach historical real-cash movements to one explicit physical cash box.

    We deliberately derive organization ids from finance rows in the *current
    tenant schema* instead of iterating every shared Organization. This avoids
    creating cross-tenant cash boxes when schema migrations run per tenant.
    Historical data had no way to distinguish multiple physical drawers, so all
    legacy cash is assigned to a clearly labelled migration/default box without
    inventing a split that cannot be proven from source data.
    """
    CashBox = apps.get_model("billing", "CashBox")
    FinancialTransaction = apps.get_model("billing", "FinancialTransaction")
    BankAccount = apps.get_model("billing", "BankAccount")
    PettyCashFund = apps.get_model("billing", "PettyCashFund")
    AccountParty = apps.get_model("billing", "AccountParty")

    organization_ids = set()
    for model in (FinancialTransaction, BankAccount, PettyCashFund, AccountParty):
        organization_ids.update(
            model.objects.exclude(organization_id__isnull=True)
            .values_list("organization_id", flat=True)
            .distinct()
        )

    for organization_id in sorted(organization_ids):
        box, _created = CashBox.objects.get_or_create(
            organization_id=organization_id,
            title="صندوق اصلی (مهاجرت)",
            defaults={"is_default": True, "is_active": True, "opening_balance": Decimal("0")},
        )
        if not box.is_default:
            # If migration is rerun on a partially prepared schema, preserve an
            # existing explicit default and use this migration box as non-default.
            has_other_default = CashBox.objects.filter(
                organization_id=organization_id, is_default=True
            ).exclude(pk=box.pk).exists()
            if not has_other_default:
                CashBox.objects.filter(pk=box.pk).update(is_default=True)
                box.is_default = True

        FinancialTransaction.objects.filter(
            organization_id=organization_id,
            cash_box_id__isnull=True,
            method="cash",
            kind__in=LEGACY_CASH_KINDS,
        ).update(cash_box_id=box.pk)

        balance = Decimal(box.opening_balance or 0)
        last_id = None
        for tx in FinancialTransaction.objects.filter(
            organization_id=organization_id,
            cash_box_id=box.pk,
        ).order_by("id").values("id", "kind", "amount"):
            amount = Decimal(tx["amount"] or 0)
            if tx["kind"] in CASH_IN:
                balance += amount
            elif tx["kind"] in CASH_OUT:
                balance -= amount
            last_id = tx["id"]
        CashBox.objects.filter(pk=box.pk).update(
            current_balance=balance,
            balance_is_initialized=True,
            balance_last_transaction_id=last_id,
            balance_updated_at=timezone.now(),
        )


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0041_v301_accounting_dates"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="CashBox",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=120)),
                ("custodian", models.CharField(blank=True, max_length=120)),
                ("opening_balance", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("current_balance", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("balance_updated_at", models.DateTimeField(blank=True, null=True)),
                ("balance_last_transaction_id", models.BigIntegerField(blank=True, null=True)),
                ("balance_is_initialized", models.BooleanField(db_index=True, default=False)),
                ("is_default", models.BooleanField(db_index=True, default=False)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("organization", models.ForeignKey(blank=True, db_index=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="%(app_label)s_%(class)s_records", to="saas.organization")),
            ],
            options={
                "verbose_name": "صندوق نقدی",
                "verbose_name_plural": "صندوق‌های نقدی",
                "ordering": ["-is_default", "title", "id"],
            },
        ),
        migrations.CreateModel(
            name="CashBoxReconciliation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("counted_balance", models.DecimalField(decimal_places=2, max_digits=18)),
                ("expected_balance", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("difference", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("adjustment_applied", models.BooleanField(db_index=True, default=False)),
                ("adjusted_at", models.DateTimeField(blank=True, null=True)),
                ("document_date", models.CharField(blank=True, max_length=20)),
                ("reconciliation_date", models.DateField(db_index=True, default=timezone.localdate)),
                ("note", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("cash_box", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="reconciliations", to="billing.cashbox")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="cashbox_reconciliations", to=settings.AUTH_USER_MODEL)),
                ("organization", models.ForeignKey(blank=True, db_index=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="%(app_label)s_%(class)s_records", to="saas.organization")),
            ],
            options={
                "verbose_name": "مغایرت‌گیری صندوق",
                "verbose_name_plural": "مغایرت‌گیری‌های صندوق",
                "ordering": ["-reconciliation_date", "-id"],
            },
        ),
        migrations.AddField(
            model_name="financialtransaction",
            name="cash_box",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="transactions", to="billing.cashbox"),
        ),
        migrations.AddField(
            model_name="invoice",
            name="deposit_transaction",
            field=models.OneToOneField(blank=True, help_text="سند دریافت واقعی بیعانه پذیرش؛ برای داده‌های قدیمی ممکن است خالی باشد.", null=True, on_delete=django.db.models.deletion.PROTECT, related_name="intake_deposit_invoice", to="billing.financialtransaction"),
        ),
        migrations.AlterField(
            model_name="financialtransaction",
            name="kind",
            field=models.CharField(choices=[
                ("receipt", "دریافت"), ("payment", "پرداخت"), ("expense", "هزینه"),
                ("petty_in", "شارژ تنخواه"), ("petty_out", "خرج از تنخواه"),
                ("party_debt", "بدهکار شدن طرف حساب"), ("party_credit", "بستانکار شدن / بازگشت بدهی طرف حساب"),
                ("purchase", "خرید قطعه"), ("sale", "فروش قطعه"), ("sale_return", "مرجوعی فروش / زیان"),
                ("cash_withdrawal", "انتقال بانک به صندوق"), ("cash_deposit", "انتقال صندوق به بانک"),
            ], max_length=20),
        ),
        migrations.AddConstraint(
            model_name="cashbox",
            constraint=models.UniqueConstraint(fields=("organization", "title"), name="billing_org_cashbox_title_unique"),
        ),
        migrations.AddConstraint(
            model_name="cashbox",
            constraint=models.CheckConstraint(condition=models.Q(opening_balance__gte=0), name="billing_cashbox_opening_nonnegative"),
        ),
        migrations.AddConstraint(
            model_name="cashbox",
            constraint=models.UniqueConstraint(condition=models.Q(("is_default", True)), fields=("organization",), name="billing_org_default_cashbox_unique"),
        ),
        migrations.AddConstraint(
            model_name="cashboxreconciliation",
            constraint=models.CheckConstraint(condition=models.Q(counted_balance__gte=0), name="billing_cashrec_counted_nonnegative"),
        ),
        migrations.AddIndex(
            model_name="cashbox",
            index=models.Index(fields=["organization", "is_active", "id"], name="cashbox_org_active_idx"),
        ),
        migrations.AddIndex(
            model_name="cashboxreconciliation",
            index=models.Index(fields=["organization", "cash_box", "reconciliation_date"], name="cashrec_org_box_date_idx"),
        ),
        migrations.AddIndex(
            model_name="financialtransaction",
            index=models.Index(fields=["cash_box", "transaction_date", "id"], name="fintx_cashbox_date_idx"),
        ),
        migrations.RunPython(backfill_default_cashboxes, migrations.RunPython.noop),
    ]
