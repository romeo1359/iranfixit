from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0003_update_repair_status_choices"),
        ("technicians", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="RepairIssueCost",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=200)),
                ("part_name", models.CharField(blank=True, max_length=200)),
                ("part_quality", models.CharField(choices=[("original", "اصلی"), ("high_copy", "های کپی"), ("copy", "کپی"), ("used", "استوک"), ("none", "بدون قطعه")], default="none", max_length=20)),
                ("part_buy_price", models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                ("part_profit", models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                ("seller", models.CharField(blank=True, max_length=200)),
                ("payment_method", models.CharField(choices=[("cash", "نقدی"), ("credit", "نسیه"), ("card", "کارت"), ("transfer", "کارت به کارت"), ("none", "ثبت نشده")], default="none", max_length=20)),
                ("technician_fee", models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                ("shop_profit", models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                ("extra_cost", models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                ("note", models.TextField(blank=True)),
                ("is_done", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("repair", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="issue_costs", to="repairs.repair")),
                ("technician", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to="technicians.technician")),
            ],
            options={
                "ordering": ["id"],
            },
        ),
    ]
