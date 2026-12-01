from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0090_large_data_search_indexes")]

    operations = [
        migrations.AddField(model_name="repairissuecost", name="technician_proposed_status", field=models.CharField(blank=True, db_index=True, max_length=30)),
        migrations.AddField(model_name="repairissuecost", name="technician_proposed_note", field=models.CharField(blank=True, max_length=500)),
        migrations.AddField(model_name="repairissuecost", name="technician_proposed_at", field=models.DateTimeField(blank=True, null=True)),
    ]
