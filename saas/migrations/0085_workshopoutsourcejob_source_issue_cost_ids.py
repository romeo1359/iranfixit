from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0084_platformrepairobservation_customer_type"),
    ]

    operations = [
        migrations.AddField(
            model_name="workshopoutsourcejob",
            name="source_issue_cost_ids",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
