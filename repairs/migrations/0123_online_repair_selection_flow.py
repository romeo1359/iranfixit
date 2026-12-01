from django.db import migrations, models
import django.db.models.deletion
from django.utils import timezone


def backfill_selected_offer(apps, schema_editor):
    Lead = apps.get_model("repairs", "OnlineRepairLead")
    Connection = apps.get_model("repairs", "OnlineRepairConnection")
    db_alias = schema_editor.connection.alias
    rows = Connection.objects.using(db_alias).filter(status="active").values_list(
        "lead_id", "offer_id", "established_at"
    )
    for lead_id, offer_id, established_at in rows.iterator(chunk_size=500):
        Lead.objects.using(db_alias).filter(
            pk=lead_id, selected_offer_id__isnull=True
        ).update(
            selected_offer_id=offer_id,
            selected_offer_at=established_at or timezone.now(),
        )


class Migration(migrations.Migration):
    dependencies = [("repairs", "0122_supplier_warranty_policy")]

    operations = [
        migrations.AddField(
            model_name="onlinerepairlead",
            name="selected_offer",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="currently_selected_for_leads",
                to="repairs.onlinerepairoffer",
            ),
        ),
        migrations.AddField(
            model_name="onlinerepairlead",
            name="selected_offer_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="onlinerepairlead",
            name="customer_repaired_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(backfill_selected_offer, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="onlinerepairlead",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "پیش‌نویس"),
                    ("otp_sent", "کد تایید ارسال شده"),
                    ("proposal_open", "منتشر شده برای قیمت‌دهی تعمیرگاه‌ها"),
                    ("priced", "دارای پیشنهاد قیمت"),
                    ("customer_notified", "اطلاع‌رسانی به مشتری انجام شد"),
                    ("matched", "ارتباط با تعمیرگاه تأیید شد"),
                    ("converted", "تبدیل به پذیرش شد"),
                    ("customer_repaired", "مشتری اعلام کرد تعمیر انجام شده است"),
                    ("expired", "منقضی شده"),
                ],
                default="draft",
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="onlinerepairconnection",
            name="lead",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="connections",
                to="repairs.onlinerepairlead",
            ),
        ),
        migrations.AlterField(
            model_name="onlinerepairconnection",
            name="offer",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="connections",
                to="repairs.onlinerepairoffer",
            ),
        ),
        migrations.AddConstraint(
            model_name="onlinerepairconnection",
            constraint=models.UniqueConstraint(
                condition=models.Q(status="active"),
                fields=("lead",),
                name="unique_active_online_repair_connection",
            ),
        ),
    ]
