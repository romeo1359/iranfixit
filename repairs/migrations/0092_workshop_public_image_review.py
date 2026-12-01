from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0091_repair_issue_technician_status_proposal")]

    operations = [
        migrations.AddField(model_name="workshopprofile", name="logo_image_status", field=models.CharField(choices=[("none", "بدون تصویر"), ("pending", "در انتظار تأیید"), ("approved", "تأیید شده"), ("rejected", "رد شده")], db_index=True, default="approved", max_length=20)),
        migrations.AddField(model_name="workshopprofile", name="cover_image_status", field=models.CharField(choices=[("none", "بدون تصویر"), ("pending", "در انتظار تأیید"), ("approved", "تأیید شده"), ("rejected", "رد شده")], db_index=True, default="approved", max_length=20)),
    ]
