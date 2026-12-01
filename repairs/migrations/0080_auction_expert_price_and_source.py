from django.db import migrations, models


def backfill(apps, schema_editor):
    AuctionItem = apps.get_model("repairs", "AuctionItem")
    if hasattr(AuctionItem, "expert_price_source"):
        AuctionItem.objects.filter(expert_price__gt=0, valuation_average__gt=0).update(
            expert_price_source="workshop",
            expert_price_set_by_label="میانگین کارشناسی تعمیرگاه‌ها",
        )


class Migration(migrations.Migration):
    dependencies = [("repairs", "0079_sms_choice_state_alignment")]
    operations = [
        migrations.AddField(
            model_name="auctionitem",
            name="expert_price_source",
            field=models.CharField(choices=[("none", "بدون قیمت کارشناسی"), ("workshop", "میانگین تعمیرگاه‌ها"), ("superadmin", "قیمت رسمی سوپرادمین")], db_index=True, default="none", max_length=20),
        ),
        migrations.AddField(
            model_name="auctionitem",
            name="expert_price_set_by_label",
            field=models.CharField(blank=True, max_length=180),
        ),
        migrations.AddField(
            model_name="auctionitem",
            name="expert_price_set_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
