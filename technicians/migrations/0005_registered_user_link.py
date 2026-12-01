from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("technicians", "0004_technician_organization"),
    ]

    operations = [
        migrations.AddField(
            model_name="technician",
            name="user",
            field=models.ForeignKey(blank=True, help_text="حساب تعمیرکار ثبت‌نام‌شده در سامانه؛ یک تعمیرکار می‌تواند در چند تعمیرگاه عضو باشد.", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="technician_workshop_profiles", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name="technician",
            name="username",
            field=models.CharField(blank=True, db_index=True, max_length=150),
        ),
        migrations.AddConstraint(
            model_name="technician",
            constraint=models.UniqueConstraint(condition=Q(("user__isnull", False)), fields=("organization", "user"), name="technicians_unique_org_user"),
        ),
    ]
