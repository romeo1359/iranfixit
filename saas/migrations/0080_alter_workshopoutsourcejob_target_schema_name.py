from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0079_part_market_fee_ledger"),
    ]

    operations = [
        migrations.AlterField(
            model_name="workshopoutsourcejob",
            name="target_schema_name",
            field=models.CharField(blank=True, max_length=63),
        ),
    ]
