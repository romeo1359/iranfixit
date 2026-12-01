from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billing", "0026_accountparty_credit_and_debt_reminder")]

    operations = [
        migrations.AddField(
            model_name="pettycashfund",
            name="account_number",
            field=models.CharField(blank=True, max_length=80),
        ),
        migrations.AddField(
            model_name="pettycashfund",
            name="card_number",
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.AddField(
            model_name="financialtransaction",
            name="document_number",
            field=models.CharField(blank=True, db_index=True, max_length=80),
        ),
    ]
