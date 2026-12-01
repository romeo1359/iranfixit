from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0099_personprofile_needs_review"),
    ]

    operations = [
        migrations.CreateModel(
            name="RepairAccessory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=200)),
                ("source_system", models.CharField(blank=True, db_index=True, max_length=60)),
                ("legacy_key", models.CharField(blank=True, max_length=160)),
                ("needs_review", models.BooleanField(db_index=True, default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "organization",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="%(app_label)s_%(class)s_records",
                        to="saas.organization",
                    ),
                ),
                (
                    "repair",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="received_accessories",
                        to="repairs.repair",
                    ),
                ),
            ],
            options={"ordering": ["repair_id", "id"]},
        ),
        migrations.AddConstraint(
            model_name="repairaccessory",
            constraint=models.UniqueConstraint(
                condition=models.Q(("legacy_key__gt", "")),
                fields=("organization", "source_system", "legacy_key"),
                name="repair_accessory_legacy_key_unique",
            ),
        ),
        migrations.AddIndex(
            model_name="repairaccessory",
            index=models.Index(
                fields=["organization", "repair", "id"],
                name="repair_accessory_repair_idx",
            ),
        ),
    ]
