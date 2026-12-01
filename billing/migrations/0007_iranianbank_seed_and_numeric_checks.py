# Generated for IranFixit seed of Iranian banks and numeric national code validation
from django.db import migrations, models
import django.core.validators
import django.db.models.deletion

BANKS = [('بانک ملی ایران', '010'), ('بانک سپه', '015'), ('بانک صنعت و معدن', '011'), ('بانک کشاورزی', '016'), ('بانک مسکن', '014'), ('پست بانک ایران', '021'), ('بانک توسعه صادرات ایران', '020'), ('بانک توسعه تعاون', '022'), ('بانک اقتصاد نوین', '055'), ('بانک پارسیان', '054'), ('بانک پاسارگاد', '057'), ('بانک کارآفرین', '053'), ('بانک سامان', '056'), ('بانک سینا', '059'), ('بانک سرمایه', '058'), ('بانک شهر', '061'), ('بانک دی', '066'), ('بانک گردشگری', '064'), ('بانک ایران زمین', '069'), ('بانک خاورمیانه', '078'), ('بانک آینده', '062'), ('بانک ملل', '075'), ('بانک تجارت', '018'), ('بانک ملت', '012'), ('بانک صادرات ایران', '019'), ('بانک رفاه کارگران', '013'), ('بانک قرض\u200cالحسنه مهر ایران', '060'), ('بانک قرض\u200cالحسنه رسالت', '070')]

def seed_banks(apps, schema_editor):
    IranianBank = apps.get_model("billing", "IranianBank")
    for name, code in BANKS:
        IranianBank.objects.update_or_create(name=name, defaults={"code": code, "is_active": True})

def unseed_banks(apps, schema_editor):
    IranianBank = apps.get_model("billing", "IranianBank")
    IranianBank.objects.filter(name__in=[name for name, code in BANKS]).delete()

class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0006_spend_received_check"),
    ]

    operations = [
        migrations.CreateModel(
            name="IranianBank",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=120, unique=True)),
                ("code", models.CharField(blank=True, max_length=10)),
                ("is_active", models.BooleanField(default=True)),
            ],
            options={"verbose_name": "بانک ایران", "verbose_name_plural": "بانک‌های ایران", "ordering": ["name"]},
        ),
        migrations.AddField(
            model_name="bankaccount",
            name="bank_ref",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="accounts", to="billing.iranianbank"),
        ),
        migrations.AlterField(
            model_name="check",
            name="recipient_national_id",
            field=models.CharField(default="", max_length=10, validators=[django.core.validators.RegexValidator("^\\d{10}$", "کد ملی باید دقیقاً ۱۰ رقم عددی باشد.")]),
        ),
        migrations.RunPython(seed_banks, unseed_banks),
    ]
