from django.db import migrations, models

POLICIES = [
    ("customer", "کرایه پیک جداگانه و به عهده مشتری"),
    ("workshop_free", "رایگان برای مشتری؛ هزینه با تعمیرگاه"),
]


def migrate_policy(apps, schema_editor):
    WorkshopProfile = apps.get_model("repairs", "WorkshopProfile")
    CustomerRepairRequest = apps.get_model("repairs", "CustomerRepairRequest")
    OnlineRepairLead = apps.get_model("repairs", "OnlineRepairLead")
    WorkshopProfile.objects.filter(courier_fee_policy="deduct_from_invoice").update(
        courier_fee_policy="workshop_free", courier_fee_customer_can_choose=False
    )
    WorkshopProfile.objects.update(courier_fee_customer_can_choose=False)
    CustomerRepairRequest.objects.filter(pickup_fee_policy="deduct_from_invoice").update(pickup_fee_policy="workshop_free", pickup_fee_amount=0, pickup_fee_payment_status="not_required")
    OnlineRepairLead.objects.filter(pickup_fee_policy="deduct_from_invoice").update(pickup_fee_policy="workshop_free", pickup_fee_amount=0)


class Migration(migrations.Migration):
    dependencies = [("repairs", "0112_courier_delivery_terms")]
    operations = [
        migrations.RunPython(migrate_policy, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="workshopprofile", name="courier_fee_policy",
            field=models.CharField(choices=POLICIES, default="customer", max_length=30),
        ),
        migrations.AlterField(
            model_name="customerrepairrequest", name="pickup_fee_policy",
            field=models.CharField(choices=POLICIES, default="customer", max_length=30),
        ),
        migrations.AlterField(
            model_name="onlinerepairlead", name="pickup_fee_policy",
            field=models.CharField(choices=POLICIES, default="customer", max_length=30),
        ),
    ]
