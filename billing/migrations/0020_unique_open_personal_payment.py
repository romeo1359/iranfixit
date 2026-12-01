from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0019_personal_payment_transaction"),
    ]

    operations = [
        migrations.AddField(
            model_name="personalpaymenttransaction",
            name="notification_claimed_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="personalpaymenttransaction",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status__in", ["created", "pending"])),
                fields=("party", "link_public_id"),
                name="billing_unique_open_personal_payment",
            ),
        ),
    ]
