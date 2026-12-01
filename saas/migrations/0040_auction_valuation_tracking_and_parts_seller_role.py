from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0039_auction_valuation_assignment")]
    operations = [
        migrations.AlterField(
            model_name="organizationmembership",
            name="role",
            field=models.CharField(choices=[("owner", "مالک"), ("admin", "مدیر کل"), ("manager", "مدیر داخلی"), ("secretary", "منشی"), ("reception", "پذیرش"), ("accountant", "حسابدار"), ("technician", "تعمیرکار عضو"), ("parts_seller", "قطعه‌فروش"), ("courier", "پیک همکار")], max_length=20),
        ),
        migrations.AddField(model_name="auctionvaluationassignment", name="viewed_at", field=models.DateTimeField(blank=True, db_index=True, null=True)),
        migrations.AddField(model_name="auctionvaluationassignment", name="expires_at", field=models.DateTimeField(blank=True, db_index=True, null=True)),
        migrations.AddField(model_name="auctionvaluationassignment", name="admin_note", field=models.CharField(blank=True, max_length=500)),
    ]
