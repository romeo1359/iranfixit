from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("customers", "0010_customer_canonical_location")]

    operations = [
        migrations.AddField(
            model_name="customer",
            name="external_organization_id",
            field=models.PositiveBigIntegerField(blank=True, db_index=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="customer",
            constraint=models.UniqueConstraint(
                condition=models.Q(external_organization_id__isnull=False),
                fields=("organization", "external_organization_id"),
                name="customers_org_external_org_unique",
            ),
        ),
    ]
