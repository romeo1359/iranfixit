from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0005_repair_repair_result_repair_result_note"),
    ]

    operations = [
        migrations.CreateModel(
            name="RepairNotification",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(choices=[("ready_customer", "اعلان آماده تحویل به مشتری"), ("waiting_part_customer", "اعلان منتظر قطعه به مشتری"), ("waiting_part_supplier", "اعلان تامین قطعه"), ("waiting_coordination_customer", "اعلان منتظر هماهنگی به مشتری")], max_length=40)),
                ("recipient", models.CharField(max_length=200)),
                ("message", models.TextField()),
                ("link", models.URLField(blank=True)),
                ("is_sent", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("repair", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="notifications", to="repairs.repair")),
            ],
            options={
                "ordering": ["-created_at"],
            },
        ),
        migrations.CreateModel(
            name="CustomerRepairRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("payment_method", models.CharField(blank=True, choices=[("gateway", "درگاه پرداخت"), ("on_delivery", "پرداخت در محل")], max_length=20)),
                ("discount_code", models.CharField(blank=True, max_length=50)),
                ("courier_requested", models.BooleanField(default=False)),
                ("note", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("repair", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="customer_request", to="repairs.repair")),
            ],
        ),
    ]
