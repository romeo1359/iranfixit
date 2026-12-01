from django.db import migrations, models
import django.db.models.deletion


def seed_catalog(apps, schema_editor):
    PlatformCatalogItem = apps.get_model('saas', 'PlatformCatalogItem')
    defaults = []
    brands = ['Apple', 'Samsung', 'Xiaomi', 'Huawei', 'Honor', 'Nokia', 'Motorola', 'Sony', 'LG', 'OnePlus', 'Oppo', 'Vivo', 'Realme', 'Nothing', 'Google', 'Asus', 'Lenovo', 'Meizu', 'Tecno', 'Infinix']
    for i, name in enumerate(brands):
        defaults.append(('device_brand', name, '', '', i * 10, ''))
    model_rows = [
        ('Apple','iPhone 15 Pro Max'),('Apple','iPhone 15 Pro'),('Apple','iPhone 14 Pro Max'),('Apple','iPhone 13'),('Apple','iPhone 11'),
        ('Samsung','Galaxy S24 Ultra'),('Samsung','Galaxy S23 Ultra'),('Samsung','Galaxy A54'),('Samsung','Galaxy A34'),('Samsung','Galaxy A14'),
        ('Xiaomi','Redmi Note 13 Pro'),('Xiaomi','Redmi Note 12'),('Xiaomi','Poco X6 Pro'),('Huawei','P30 Pro'),('Honor','X9a'),
    ]
    for i, (brand, model) in enumerate(model_rows):
        defaults.append(('device_model', model, '', brand, i * 10, ''))
    issue_groups = {
        'صفحه‌نمایش و تاچ': ['شکستگی ال‌سی‌دی', 'تصویر ندارد', 'خط روی تصویر', 'لکه یا هاله تصویر', 'تاچ کار نمی‌کند', 'تاچ خودکار می‌زند', 'تعویض گلس', 'سوختگی تصویر OLED'],
        'باتری و شارژ': ['شارژ نمی‌شود', 'شارژ کند است', 'سوکت شارژ خراب است', 'باتری زود خالی می‌شود', 'باتری باد کرده است', 'شارژ قطع و وصل می‌شود'],
        'برد و روشن‌شدن': ['خاموشی کامل', 'روشن نمی‌شود', 'ریست ناگهانی', 'گیر کردن روی لوگو', 'آب‌خوردگی', 'اتصال کوتاه برد', 'خرابی آی‌سی تغذیه'],
        'آنتن و ارتباطات': ['آنتن ندارد', 'آنتن ضعیف است', 'سیم‌کارت را شناسایی نمی‌کند', 'وای‌فای کار نمی‌کند', 'بلوتوث کار نمی‌کند', 'GPS دقیق نیست'],
        'صدا و مکالمه': ['اسپیکر صدا ندارد', 'صدای اسپیکر ضعیف است', 'میکروفون کار نمی‌کند', 'کپسول مکالمه صدا ندارد', 'ویبره کار نمی‌کند'],
        'دوربین': ['دوربین عقب کار نمی‌کند', 'دوربین جلو کار نمی‌کند', 'دوربین فوکوس نمی‌کند', 'فلش کار نمی‌کند', 'شیشه دوربین شکسته است'],
        'نرم‌افزار و امنیت': ['فراموشی رمز صفحه', 'حذف FRP', 'مشکل Apple ID یا iCloud', 'فلش و نصب رام', 'بکاپ‌گیری اطلاعات', 'بازیابی اطلاعات'],
        'بدنه و کلیدها': ['کلید پاور کار نمی‌کند', 'کلید ولوم خراب است', 'قاب یا شاسی شکسته است', 'درب پشت شکسته است', 'خشاب سیم‌کارت گیر کرده است'],
    }
    order = 0
    for category, items in issue_groups.items():
        for name in items:
            defaults.append(('customer_issue', name, category, '', order, ''))
            order += 10
    accessories = ['دستگاه تنها', 'سیم‌کارت ۱', 'سیم‌کارت ۲', 'کارت حافظه', 'خشاب سیم‌کارت', 'قاب محافظ', 'گلس یا محافظ صفحه', 'شارژر کامل', 'آداپتور شارژ', 'کابل شارژ', 'هندزفری', 'قلم دستگاه', 'جعبه دستگاه', 'سوزن سیم‌کارت', 'باتری جداگانه', 'پاوربانک', 'سایر متعلقات']
    for i, name in enumerate(accessories):
        defaults.append(('accessory', name, '', '', i * 10, ''))
    colors = ['مشکی', 'سفید', 'نقره‌ای', 'طلایی', 'خاکستری', 'آبی', 'سبز', 'بنفش', 'قرمز', 'صورتی', 'زرد', 'کرم']
    for i, name in enumerate(colors):
        defaults.append(('device_color', name, '', '', i * 10, ''))
    categories = ['ال‌سی‌دی و تاچ', 'باتری', 'سوکت و فلت شارژ', 'دوربین', 'اسپیکر و میکروفون', 'بدنه و قاب', 'برد و آی‌سی', 'فلت‌ها و کلیدها', 'سیم‌کارت و خشاب', 'سایر قطعات']
    for i, name in enumerate(categories):
        defaults.append(('part_category', name, '', '', i * 10, ''))
    qualities = [('اصلی','original'), ('اورجینال سرویس‌پک','service_pack'), ('های‌کپی','high_copy'), ('کپی','copy'), ('استوک','used'), ('متفرقه','other')]
    for i, (name, code) in enumerate(qualities):
        defaults.append(('part_quality', name, '', '', i * 10, code))
    for item_type, name, category, parent, sort_order, code in defaults:
        PlatformCatalogItem.objects.update_or_create(
            item_type=item_type,
            name=name,
            category=category,
            parent_name=parent,
            defaults={'sort_order': sort_order, 'is_active': True, 'code': code or '', 'description': ''},
        )


class Migration(migrations.Migration):
    dependencies = [
        ('saas', '0005_alter_platformauditlog_action_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='PlatformCatalogItem',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('item_type', models.CharField(choices=[('device_brand', 'برند گوشی'), ('device_model', 'مدل گوشی'), ('customer_issue', 'عیب عنوان‌شده مشتری'), ('accessory', 'متعلقات پذیرش'), ('device_color', 'رنگ دستگاه یا قطعه'), ('part_category', 'دسته قطعه'), ('part_quality', 'کیفیت قطعه')], db_index=True, max_length=30)),
                ('name', models.CharField(max_length=160)),
                ('code', models.SlugField(allow_unicode=True, blank=True, max_length=120)),
                ('category', models.CharField(blank=True, help_text='برای عیوب، نام گروه مثل صفحه‌نمایش یا باتری را وارد کنید.', max_length=120)),
                ('parent_name', models.CharField(blank=True, help_text='برای مدل گوشی، نام برند مادر را وارد کنید.', max_length=160)),
                ('description', models.CharField(blank=True, max_length=280)),
                ('sort_order', models.PositiveIntegerField(default=0)),
                ('is_active', models.BooleanField(db_index=True, default=True)),
                ('metadata', models.JSONField(blank=True, default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'verbose_name': 'آیتم کاتالوگ مرکزی',
                'verbose_name_plural': 'کاتالوگ مرکزی سامانه',
                'ordering': ['item_type', 'category', 'sort_order', 'name'],
            },
        ),
        migrations.AddConstraint(
            model_name='platformcatalogitem',
            constraint=models.UniqueConstraint(fields=('item_type', 'name', 'category', 'parent_name'), name='saas_unique_platform_catalog_item'),
        ),
        migrations.RunPython(seed_catalog, migrations.RunPython.noop),
    ]
