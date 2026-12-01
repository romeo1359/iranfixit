from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billing", "0035_account_party_business_roles")]

    operations = [
        migrations.AddField(
            model_name="accountparty",
            name="ledger_only",
            field=models.BooleanField(
                db_index=True,
                default=False,
                help_text="مانده این حساب فقط از اسناد دفتر محاسبه شود و فاکتور به آن اضافه نشود.",
            ),
        ),
        migrations.AddField(
            model_name="financialtransaction",
            name="is_immutable",
            field=models.BooleanField(
                db_index=True,
                default=False,
                help_text="سندهای آرشیوی مهاجرت‌شده فقط با سند اصلاحی قابل اصلاح هستند.",
            ),
        ),
    ]
