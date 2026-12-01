from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("repairs", "0035_partseller_province_country"),
    ]

    operations = [
        migrations.AddField(
            model_name="partrequest",
            name="batch_code",
            field=models.CharField(blank=True, db_index=True, max_length=24),
        ),
        migrations.AddField(
            model_name="partrequest",
            name="batch_title",
            field=models.CharField(blank=True, max_length=200),
        ),
        migrations.AddField(
            model_name="partoffer",
            name="delivery_speed",
            field=models.CharField(
                choices=[
                    ("immediate", "ارسال فوری همین حالا"),
                    ("today", "امروز"),
                    ("tomorrow", "فردا"),
                    ("date", "در تاریخ"),
                ],
                default="today",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="partoffer",
            name="delivery_date",
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.AddField(
            model_name="partoffer",
            name="shipping_method",
            field=models.CharField(
                choices=[
                    ("pickup", "حضوری"),
                    ("post", "پست پیشتاز"),
                    ("tipax", "تیپاکس"),
                    ("mahex", "ماهکس"),
                    ("bus", "اتوبوس"),
                ],
                default="pickup",
                max_length=20,
            ),
        ),
    ]
