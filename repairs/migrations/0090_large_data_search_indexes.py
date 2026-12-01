from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0089_inventory_returns_scrap_and_colors")]
    operations = [
        migrations.AddIndex(model_name="repair", index=models.Index(fields=["organization", "status", "updated_at"], name="repair_org_status_idx")),
        migrations.AddIndex(model_name="repair", index=models.Index(fields=["organization", "repair_result"], name="repair_org_result_idx")),
        migrations.AddIndex(model_name="repair", index=models.Index(fields=["device", "created_at"], name="repair_device_date_idx")),
        migrations.AddIndex(model_name="inventorypart", index=models.Index(fields=["organization", "is_active"], name="invpart_org_active_idx")),
        migrations.AddIndex(model_name="inventorypart", index=models.Index(fields=["organization", "updated_at"], name="invpart_org_updated_idx")),
        migrations.AddIndex(model_name="inventorymovement", index=models.Index(fields=["organization", "kind", "created_at"], name="invmove_org_kind_idx")),
        migrations.AddIndex(model_name="inventorymovement", index=models.Index(fields=["part", "created_at"], name="invmove_part_date_idx")),
    ]
