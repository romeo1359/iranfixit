from django.db import migrations, models
import django.core.validators
from decimal import Decimal


def seed_durations(apps, schema_editor):
    Plan = apps.get_model("saas", "SubscriptionPlan")
    Plan.objects.filter(code="free").update(duration_months=18)
    Plan.objects.filter(code="annual-panel").update(duration_months=12)


class Migration(migrations.Migration):
    dependencies = [("saas", "0023_platform_branding")]
    operations = [
        migrations.AddField(
            model_name="subscriptionplan",
            name="duration_months",
            field=models.PositiveIntegerField(default=12, help_text="مدت اعتبار پلن از زمان فعال‌سازی"),
        ),
        migrations.AddField(
            model_name="subscriptionplan",
            name="discount_percent",
            field=models.DecimalField(decimal_places=2, default=0, help_text="درصد تخفیف فروش پلن بین صفر تا صد", max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)]),
        ),
        migrations.RunPython(seed_durations, migrations.RunPython.noop),
    ]
