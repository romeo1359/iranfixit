from django.db import migrations


def seed_defaults(apps, schema_editor):
    SmsTemplate = apps.get_model('repairs', 'SmsTemplate')
    SmsProviderSetting = apps.get_model('repairs', 'SmsProviderSetting')
    WarrantyPlan = apps.get_model('repairs', 'WarrantyPlan')
    RepairNotification = apps.get_model('repairs', 'RepairNotification')

    templates = {
        'repair_received': ('پذیرش تعمیر', '{customer_name} عزیز، دستگاه {device} با شماره قبض {repair_code} پذیرش شد. پیگیری: {online_link}'),
        'ready_customer': ('آماده تحویل', '{customer_name} عزیز، دستگاه شما با قبض {repair_code} آماده تحویل است. مانده: {amount_due} تومان. {online_link}'),
        'waiting_part_customer': ('منتظر قطعه', '{customer_name} عزیز، تعمیر قبض {repair_code} منتظر تامین قطعه است. پس از تامین اطلاع‌رسانی می‌شود.'),
        'delivered_warranty': ('تحویل و گارانتی', '{customer_name} عزیز، دستگاه قبض {repair_code} تحویل شد. کد گارانتی: {warranty_code} تا {warranty_end}. شرایط: {online_link}'),
        'warranty_expiring': ('یادآوری پایان گارانتی', '{customer_name} عزیز، گارانتی قبض {repair_code} با کد {warranty_code} در تاریخ {warranty_end} پایان می‌یابد.'),
        'debt_reminder': ('یادآوری بدهی', '{customer_name} عزیز، مانده حساب شما بابت قبض {repair_code}: {amount_due} تومان است. {online_link}'),
    }
    for code, (title, body) in templates.items():
        SmsTemplate.objects.get_or_create(code=code, defaults={'title': title, 'body': body, 'is_active': True})
    SmsProviderSetting.objects.get_or_create(pk=1, defaults={'provider': 'mock', 'dry_run': True, 'default_country_prefix': '98'})
    WarrantyPlan.objects.get_or_create(
        title='گارانتی پیش‌فرض تعمیرات',
        defaults={
            'duration_days': 7,
            'coverage_kind': 'service',
            'terms': 'گارانتی فقط شامل همان تعمیر انجام‌شده است و شامل ضربه، آب‌خوردگی، نوسان برق، دستکاری و ایراد جدید نمی‌شود.',
            'is_default': True,
            'is_active': True,
        },
    )
    RepairNotification.objects.filter(is_sent=True).update(delivery_status='manual_done')
    RepairNotification.objects.filter(is_sent=False).update(delivery_status='queued')


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ('repairs', '0025_smsprovidersetting_smstemplate_warrantyplan_and_more'),
    ]

    operations = [
        migrations.RunPython(seed_defaults, noop),
    ]
