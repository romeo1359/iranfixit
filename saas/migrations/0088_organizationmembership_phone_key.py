from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0087_workshopoutsourceissue"),
    ]

    operations = [
        migrations.AddField(
            model_name="organizationmembership",
            name="phone_key",
            field=models.CharField(blank=True, db_index=True, default="", max_length=20),
        ),
        migrations.AddField(
            model_name="organizationmembership",
            name="phone_unique_enforced",
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AlterField(
            model_name="organizationmembership",
            name="phone_unique_enforced",
            field=models.BooleanField(db_index=True, default=True),
        ),
        migrations.AddConstraint(
            model_name="organizationmembership",
            constraint=models.UniqueConstraint(
                condition=models.Q(phone_unique_enforced=True) & ~models.Q(phone_key=""),
                fields=("organization", "phone_key"),
                name="saas_unique_org_member_phone",
            ),
        ),
    ]
