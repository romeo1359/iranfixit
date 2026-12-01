from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("devices", "0013_imeireport_tracking_code")]
    operations = [
        migrations.AddField(model_name="tacdeviceidentity", name="image", field=models.ImageField(blank=True, null=True, upload_to="catalog/device-models/")),
        migrations.AddField(model_name="tacdeviceidentity", name="internal_note", field=models.TextField(blank=True)),
        migrations.AddField(model_name="tacdeviceidentity", name="sort_order", field=models.PositiveIntegerField(db_index=True, default=0)),
        migrations.AlterModelOptions(
            name="tacdeviceidentity",
            options={"ordering": ["sort_order", "brand", "marketing_name", "technical_model", "-last_seen_at"], "verbose_name": "شناسه TAC دستگاه", "verbose_name_plural": "شناسه‌های TAC دستگاه"},
        ),
    ]
