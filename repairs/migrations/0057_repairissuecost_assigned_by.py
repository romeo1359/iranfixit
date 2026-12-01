from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("repairs", "0056_repair_estimated_customer_cost_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="repairissuecost",
            name="assigned_by",
            field=models.ForeignKey(
                blank=True,
                help_text="مدیر یا کاربری که این پذیرش/آیتم را به تعمیرکار ارجاع داده است.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="assigned_repair_issue_costs",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
