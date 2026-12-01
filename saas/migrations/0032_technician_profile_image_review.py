from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0031_platform_branding_home_seo"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="accountprofile",
            name="profile_image",
            field=models.ImageField(blank=True, null=True, upload_to="saas/technicians/profiles/%Y/%m/"),
        ),
        migrations.AddField(
            model_name="accountprofile",
            name="profile_image_status",
            field=models.CharField(
                choices=[("none", "بدون تصویر"), ("pending", "در انتظار تأیید"), ("approved", "تأیید شده"), ("rejected", "رد شده")],
                db_index=True,
                default="none",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="accountprofile",
            name="profile_image_submitted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="accountprofile",
            name="profile_image_reviewed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="accountprofile",
            name="profile_image_reviewed_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="reviewed_technician_profile_images",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
