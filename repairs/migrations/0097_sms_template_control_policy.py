from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("repairs", "0096_financial_history_indexes")]

    operations = [
        migrations.AddField(
            model_name="smstemplate",
            name="control_policy",
            field=models.CharField(
                choices=[
                    ("tenant", "اختیار با تعمیرگاه"),
                    ("platform", "اجباری توسط سوپرادمین"),
                ],
                default="tenant",
                max_length=20,
            ),
        ),
    ]
