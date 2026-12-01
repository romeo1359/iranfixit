from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("customers", "0008_customer_search_indexes"),
    ]

    operations = [
        migrations.AddField(
            model_name="customer",
            name="needs_review",
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.RemoveConstraint(
            model_name="customer",
            name="customers_org_phone_unique",
        ),
        migrations.AddConstraint(
            model_name="customer",
            constraint=models.UniqueConstraint(
                condition=~models.Q(phone=""),
                fields=("organization", "phone"),
                name="customers_org_phone_present_unique",
            ),
        ),
    ]
