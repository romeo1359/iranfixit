from django.db import migrations


def seed_card_transfer_sms(apps, schema_editor):
    SmsTemplate = apps.get_model("repairs", "SmsTemplate")
    SmsTemplate.objects.update_or_create(
        organization_id=None,
        code="card_transfer_account",
        defaults={
            "title": "اطلاعات کارت‌به‌کارت تعمیرگاه",
            "body": "%customer_name% عزیز؛ اطلاعات پرداخت قبض %repair_code%: %bank_name%، شماره کارت %card_number%، صاحب حساب %account_holder%. مانده فعلی: %amount_due% تومان.",
            "pattern_variables": "customer_name,repair_code,bank_name,card_number,account_holder,amount_due",
            "send_mode": "text",
            "is_active": True,
            "send_automatically": False,
        },
    )


class Migration(migrations.Migration):
    dependencies = [("repairs", "0073_auction_professional_form")]
    operations = [migrations.RunPython(seed_card_transfer_sms, migrations.RunPython.noop)]
