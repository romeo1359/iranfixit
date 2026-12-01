from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("devices", "0014_tacdeviceidentity_catalog_fields")]
    operations = [
        migrations.CreateModel(
            name="ImeiTheftSighting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("imei", models.CharField(db_index=True, max_length=15)),
                ("source", models.CharField(choices=[("acceptance_popup", "هشدار پذیرش"), ("manual", "گزارش دستی")], default="acceptance_popup", max_length=30)),
                ("note", models.TextField(blank=True)),
                ("repair_code", models.CharField(blank=True, db_index=True, max_length=20)),
                ("operator_user_id", models.PositiveBigIntegerField(blank=True, db_index=True, null=True)),
                ("operator_name", models.CharField(blank=True, max_length=180)),
                ("status", models.CharField(choices=[("open", "جدید"), ("reviewed", "بررسی‌شده"), ("closed", "بسته‌شده")], db_index=True, default="open", max_length=20)),
                ("review_note", models.TextField(blank=True)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("report", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="sightings", to="devices.imeireport")),
            ],
            options={"verbose_name": "مشاهده گوشی سرقتی", "verbose_name_plural": "گزارش‌های مشاهده گوشی سرقتی", "ordering": ["-created_at"]},
        ),
        migrations.AddIndex(model_name="imeitheftsighting", index=models.Index(fields=["status", "created_at"], name="device_sighting_status")),
        migrations.AddIndex(model_name="imeitheftsighting", index=models.Index(fields=["imei", "created_at"], name="device_sighting_imei")),
    ]
