from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("customers", "0007_customer_credit_and_debt_reminder")]
    operations = [
        migrations.AddIndex(model_name="customer", index=models.Index(fields=["organization", "name"], name="cust_org_name_idx")),
        migrations.AddIndex(model_name="customer", index=models.Index(fields=["organization", "status"], name="cust_org_status_idx")),
        migrations.AddIndex(model_name="customer", index=models.Index(fields=["organization", "updated_at"], name="cust_org_updated_idx")),
    ]
