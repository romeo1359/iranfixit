from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0027_platform_ad_image_and_test_plan"),
    ]

    operations = [
        migrations.CreateModel(
            name="PaymentCallbackRoute",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("transaction_public_id", models.UUIDField(db_index=True, unique=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="payment_callback_routes", to="saas.organization")),
            ],
            options={
                "verbose_name": "مسیر بازگشت پرداخت",
                "verbose_name_plural": "مسیرهای بازگشت پرداخت",
                "ordering": ["-created_at"],
            },
        ),
    ]
