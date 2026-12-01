# Generated for IranFixit 27.0.78

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0061_referralprogramsetting_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="accountprofile",
            name="referred_by",
            field=models.ForeignKey(
                blank=True,
                help_text="معرف ثبت‌شده حساب؛ پس از ثبت فقط توسط مدیریت قابل اصلاح است.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="referred_account_profiles",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="accountprofile",
            name="referred_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
