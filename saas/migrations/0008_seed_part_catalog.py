from django.db import migrations


def seed_part_catalog(apps, schema_editor):
    PlatformCatalogItem = apps.get_model('saas', 'PlatformCatalogItem')
    categories = [
        'صفحه‌نمایش و تاچ', 'باتری و شارژ', 'برد و آی‌سی', 'دوربین و فیس‌آیدی',
        'اسپیکر و میکروفون', 'بدنه و فریم', 'فلت و کانکتور', 'لوازم جانبی و مصرفی'
    ]
    parts = {
        'صفحه‌نمایش و تاچ': ['LCD کامل با فریم', 'LCD بدون فریم', 'تاچ', 'گلس ال سی دی', 'بک‌لایت', 'فریم نمایشگر'],
        'باتری و شارژ': ['باتری', 'فلت شارژ', 'سوکت شارژ', 'برد شارژ', 'کانکتور باتری', 'آی‌سی شارژ'],
        'برد و آی‌سی': ['آی‌سی تغذیه', 'آی‌سی هارد', 'آی‌سی بیس‌باند', 'آی‌سی وای‌فای', 'آی‌سی تصویر', 'برد کامل'],
        'دوربین و فیس‌آیدی': ['دوربین جلو', 'دوربین پشت', 'فلت فیس‌آیدی', 'سنسور مجاورت', 'فلت دوربین'],
        'اسپیکر و میکروفون': ['اسپیکر مکالمه', 'اسپیکر زنگ', 'میکروفون', 'فلت ولوم', 'فلت پاور'],
        'بدنه و فریم': ['درب پشت', 'فریم میانی', 'شاسی', 'خشاب سیم‌کارت', 'دکمه پاور', 'دکمه ولوم'],
        'فلت و کانکتور': ['فلت هوم', 'فلت اثر انگشت', 'فلت آنتن', 'کانکتور ال سی دی', 'کانکتور شارژ'],
        'لوازم جانبی و مصرفی': ['چسب آب‌بندی', 'پیچ کامل', 'محافظ لنز', 'گلس محافظ', 'درپوش سوکت'],
    }
    qualities = ['اصلی', 'اورجینال سرویس‌پک', 'های‌کپی', 'کپی', 'استوک سالم', 'درجه دو']
    for index, title in enumerate(categories, 10):
        PlatformCatalogItem.objects.get_or_create(
            item_type='part_category', name=title, category='', parent_name='',
            defaults={'sort_order': index, 'is_active': True, 'description': 'دسته مرکزی قطعات برای درخواست و کنترل تأمین'}
        )
    sort = 10
    for category, names in parts.items():
        for name in names:
            PlatformCatalogItem.objects.get_or_create(
                item_type='part_item', name=name, category=category, parent_name='',
                defaults={'sort_order': sort, 'is_active': True, 'description': 'قطعه قابل انتخاب در درخواست تامین قطعه'}
            )
            sort += 10
    for index, title in enumerate(qualities, 10):
        PlatformCatalogItem.objects.get_or_create(
            item_type='part_quality', name=title, category='', parent_name='',
            defaults={'sort_order': index, 'is_active': True}
        )


class Migration(migrations.Migration):
    dependencies = [
        ('saas', '0007_platformadvertisement_dismiss_after_seconds_and_more'),
    ]
    operations = [migrations.RunPython(seed_part_catalog, migrations.RunPython.noop)]
