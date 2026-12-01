from django.db import migrations, models

def seed(apps, schema_editor):
    Model=apps.get_model('saas','PlatformHelpSetting')
    Model.objects.get_or_create(pk=1,defaults={'financial_setup_steps':['تعریف سال مالی باز','ثبت حساب بانکی و کارت‌خوان','تعریف دسته‌های هزینه','ثبت طرف‌حساب‌ها و مانده افتتاحیه','کنترل روش‌های پرداخت و لینک پرداخت شخصی']})

class Migration(migrations.Migration):
    dependencies=[('saas','0035_theft_approval_mode')]
    operations=[migrations.CreateModel(name='PlatformHelpSetting',fields=[('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),('financial_intro_title',models.CharField(default='راه‌اندازی سیستم مالی تعمیرگاه',max_length=180)),('financial_intro_body',models.TextField(default='ابتدا سال مالی، حساب‌های بانکی، کارت‌خوان‌ها، دسته هزینه‌ها و طرف‌حساب‌ها را تکمیل کنید. سپس دریافت، پرداخت، خرید، فروش و چک‌ها را فقط از مسیر اسناد مالی ثبت کنید تا سود و مانده‌ها قابل اتکا باشند.')),('financial_setup_steps',models.JSONField(blank=True,default=list)),('direct_cost_help',models.TextField(default='هزینه مستقیم شامل خرید قطعه مصرف‌شده، اجرت تعمیرکار و هزینه مستقیم همان پرونده است. هزینه‌های عمومی مانند اجاره و حقوق ثابت در هزینه عملیاتی ثبت می‌شوند.')),('net_profit_help',models.TextField(default='سود خالص = درآمد پس از تخفیف − هزینه مستقیم − هزینه عملیاتی − حقوق ثابت و سربار ثبت‌شده در دوره.')),('updated_at',models.DateTimeField(auto_now=True))],options={'verbose_name':'تنظیم راهنمای سامانه','verbose_name_plural':'تنظیمات راهنمای سامانه'}),migrations.RunPython(seed,migrations.RunPython.noop)]
