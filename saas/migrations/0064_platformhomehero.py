from django.db import migrations, models


def seed_home_heroes(apps, schema_editor):
    Hero = apps.get_model("saas", "PlatformHomeHero")
    if Hero.objects.exists():
        return
    slides = [
        {
            "eyebrow": "مدیریت حرفه‌ای تعمیرگاه",
            "title": "پذیرش، تعمیرکار، مالی و مشتری در یک جریان ساده",
            "description": "از لحظه پذیرش تا آماده‌تحویل، وضعیت تعمیر، هزینه‌ها، قطعات و پیام مشتری را یکجا مدیریت کنید.",
            "image_url": "/static/repairs/images/home-hero-workshop-3d.svg",
            "image_alt": "نمای سه‌بعدی مدیریت تعمیرگاه و پذیرش تعمیرات",
            "cta_label": "ساخت پنل تعمیرگاه",
            "cta_url": "/register/?role=workshop_owner",
            "secondary_label": "مشاهده تعمیرگاه‌ها",
            "secondary_url": "/workshops/search/",
            "sort_order": 10,
        },
        {
            "eyebrow": "پنل تعمیرکار متصل",
            "title": "ارجاع تعمیر، ثبت هزینه و تحویل نتیجه بدون دوباره‌کاری",
            "description": "تعمیرکار کارهای واگذارشده را می‌بیند، هزینه واقعی را ثبت می‌کند و نتیجه برای تأیید نهایی به تعمیرگاه برمی‌گردد.",
            "image_url": "/static/repairs/images/home-hero-technician-3d.svg",
            "image_alt": "نمای سه‌بعدی گردش کار تعمیرکار",
            "cta_label": "ثبت‌نام تعمیرکار",
            "cta_url": "/register/?role=technician",
            "secondary_label": "استعلام هزینه تعمیر",
            "secondary_url": "/repair-request/",
            "sort_order": 20,
        },
        {
            "eyebrow": "گزارش و کنترل مالی",
            "title": "تصمیم بهتر با گزارش‌های عملیاتی و مالی قابل‌فهم",
            "description": "وضعیت پذیرش‌ها، عملکرد تعمیرکاران، مانده حساب‌ها و شاخص‌های تعمیرگاه را با یک نگاه دنبال کنید.",
            "image_url": "/static/repairs/images/home-hero-analytics-3d.svg",
            "image_alt": "نمای سه‌بعدی نمودارها و گزارش تعمیرگاه",
            "cta_label": "شروع رایگان",
            "cta_url": "/register/?role=workshop_owner",
            "secondary_label": "مشاهده پلن‌ها",
            "secondary_url": "/#plans",
            "sort_order": 30,
        },
    ]
    for row in slides:
        Hero.objects.create(**row)


class Migration(migrations.Migration):
    dependencies = [("saas", "0063_courierdeliverymission")]
    operations = [
        migrations.CreateModel(
            name="PlatformHomeHero",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=180)),
                ("eyebrow", models.CharField(blank=True, max_length=100)),
                ("description", models.CharField(blank=True, max_length=420)),
                ("image", models.ImageField(blank=True, upload_to="platform/branding/home-hero/")),
                ("image_url", models.CharField(blank=True, max_length=500)),
                ("image_alt", models.CharField(blank=True, max_length=180)),
                ("cta_label", models.CharField(blank=True, max_length=80)),
                ("cta_url", models.CharField(blank=True, max_length=240)),
                ("secondary_label", models.CharField(blank=True, max_length=80)),
                ("secondary_url", models.CharField(blank=True, max_length=240)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("sort_order", models.PositiveSmallIntegerField(db_index=True, default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "اسلاید هیرو صفحه اصلی",
                "verbose_name_plural": "اسلایدهای هیرو صفحه اصلی",
                "ordering": ["sort_order", "id"],
            },
        ),
        migrations.RunPython(seed_home_heroes, migrations.RunPython.noop),
    ]
