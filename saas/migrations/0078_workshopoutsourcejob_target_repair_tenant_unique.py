from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("saas", "0077_workshopoutsourcejob_target_repair"),
    ]

    operations = [
        migrations.AlterField(
            model_name="workshopoutsourcejob",
            name="target_repair_id",
            field=models.PositiveBigIntegerField(blank=True, db_index=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="workshopoutsourcejob",
            constraint=models.UniqueConstraint(
                condition=models.Q(target_repair_id__isnull=False),
                fields=("target_organization", "target_repair_id"),
                name="saas_out_tgt_repair_uniq",
            ),
        ),
    ]
