from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0030_catalog_label_cleanup")]
    operations = [
        migrations.AddField(model_name="platformbrandingsetting", name="site_name", field=models.CharField(default="سامانه مدیریت ایران فیکس", max_length=160)),
        migrations.AddField(model_name="platformbrandingsetting", name="home_title", field=models.CharField(default="سامانه مدیریت ایران فیکس | مدیریت حرفه‌ای تعمیرات موبایل", max_length=180)),
        migrations.AddField(model_name="platformbrandingsetting", name="meta_description", field=models.CharField(default="سامانه یکپارچه مدیریت تعمیرگاه، پذیرش و رهگیری تعمیرات موبایل ایران فیکس", max_length=320)),
        migrations.AddField(model_name="platformbrandingsetting", name="meta_keywords", field=models.CharField(default="تعمیرات موبایل، مدیریت تعمیرگاه، ایران فیکس، رهگیری تعمیر", max_length=320)),
        migrations.AddField(model_name="platformbrandingsetting", name="contact_address", field=models.CharField(default="کاشان، خیابان شهید رجایی، روبروی عکاسی بهمن", max_length=320)),
        migrations.AddField(model_name="platformbrandingsetting", name="contact_phone", field=models.CharField(default="09357603886", max_length=30)),
        migrations.AddField(model_name="platformbrandingsetting", name="instagram_url", field=models.URLField(blank=True)),
        migrations.AddField(model_name="platformbrandingsetting", name="telegram_url", field=models.URLField(blank=True)),
        migrations.AddField(model_name="platformbrandingsetting", name="whatsapp_url", field=models.URLField(blank=True)),
    ]
