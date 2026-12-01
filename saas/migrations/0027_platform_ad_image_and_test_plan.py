from django.db import migrations, models


def seed_test_plan(apps, schema_editor):
    Plan = apps.get_model("saas", "SubscriptionPlan")
    Module = apps.get_model("saas", "ProductModule")
    PlanModule = apps.get_model("saas", "PlanModule")
    plan, _ = Plan.objects.update_or_create(
        code="test-30",
        defaults={
            "name": "پلن تست ۳۰ روزه",
            "tagline": "تمام ماژول‌ها برای ارزیابی واقعی سامانه با ۵ هزار تومان اعتبار پیامک",
            "badge_text": "۳۰ روز آزمایشی",
            "period": "monthly",
            "price_toman": 0,
            "duration_months": 1,
            "discount_percent": 0,
            "trial_days": 30,
            "max_internal_users": 10,
            "max_technicians": 10,
            "max_repairs_per_month": 0,
            "storage_mb": 10240,
            "sms_quota": 0,
            "allow_parts_market": True,
            "allow_auction": True,
            "allow_accounting": True,
            "allow_api": False,
            "allow_custom_domain": False,
            "is_featured": True,
            "is_public": True,
            "is_active": True,
            "sort_order": 15,
        },
    )
    for index, module in enumerate(Module.objects.filter(is_active=True).order_by("sort_order", "id")):
        PlanModule.objects.update_or_create(plan=plan, module=module, defaults={"included": True, "sort_order": index * 10})


class Migration(migrations.Migration):
    dependencies = [("saas", "0026_saas_purchase_invoice_items")]
    operations = [
        migrations.AddField(
            model_name="platformadvertisement",
            name="image",
            field=models.ImageField(blank=True, null=True, upload_to="platform/advertisements/%Y/%m/"),
        ),
        migrations.RunPython(seed_test_plan, migrations.RunPython.noop),
    ]
