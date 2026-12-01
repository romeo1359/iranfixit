from django.db import migrations, models


DEFAULT_TERMS = """درخواست پیک فقط پس از تعمیر موفق و تعیین مبلغ نهایی فعال می‌شود.
هزینه تعمیر و کرایه پیک باید پیش از انتشار مأموریت پیک از درگاه اختصاصی تعمیرگاه پرداخت شود.
مشتری باید نشانی و مختصات تحویل را صحیح ثبت کند و هنگام تحویل پاسخ‌گو باشد.
پس از تحویل دستگاه از تعمیرگاه به پیک، وضعیت مأموریت در سامانه ثبت و قابل پیگیری است.
مسئولیت پیک از لحظه ثبت تحویل دستگاه به پیک تا ثبت تحویل به مشتری مطابق قوانین و شرایط خدمت است."""


class Migration(migrations.Migration):
    dependencies = [("repairs", "0111_alter_sms_status_amount_choices")]

    operations = [
        migrations.AddField(
            model_name="workshopprofile",
            name="courier_terms",
            field=models.TextField(default=DEFAULT_TERMS),
        ),
        migrations.AddField(
            model_name="customerrepairrequest",
            name="courier_terms_accepted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="customerrepairrequest",
            name="courier_terms_version",
            field=models.CharField(blank=True, max_length=40),
        ),
    ]
