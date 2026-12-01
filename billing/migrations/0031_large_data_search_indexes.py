from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billing", "0030_expand_invoice_money_precision")]
    operations = [
        migrations.AddIndex(model_name="accountparty", index=models.Index(fields=["organization", "name"], name="party_org_name_idx")),
        migrations.AddIndex(model_name="accountparty", index=models.Index(fields=["organization", "phone"], name="party_org_phone_idx")),
        migrations.AddIndex(model_name="accountparty", index=models.Index(fields=["organization", "kind"], name="party_org_kind_idx")),
        migrations.AddIndex(model_name="inventoryinvoice", index=models.Index(fields=["organization", "document_type", "created_at"], name="invdoc_org_type_idx")),
        migrations.AddIndex(model_name="inventoryinvoice", index=models.Index(fields=["party", "created_at"], name="invdoc_party_date_idx")),
        migrations.AddIndex(model_name="financialtransaction", index=models.Index(fields=["organization", "kind", "created_at"], name="fintx_org_kind_idx")),
        migrations.AddIndex(model_name="financialtransaction", index=models.Index(fields=["party", "created_at"], name="fintx_party_date_idx")),
    ]
