from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


def set_theft_price(apps, schema_editor):
    Setting = apps.get_model("saas", "TheftReportSetting")
    Setting.objects.filter(price_toman__lte=0).update(price_toman=36500)


class Migration(migrations.Migration):
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL), ("saas", "0048_detach_part_categories_from_brands")]
    operations = [
        migrations.AlterField(model_name="theftreportsetting", name="price_toman", field=models.DecimalField(decimal_places=2, default=36500, max_digits=14)),
        migrations.AddField(model_name="theftreportsetting", name="base_validity_days", field=models.PositiveSmallIntegerField(default=30)),
        migrations.AddField(model_name="theftreportsetting", name="renewal_months", field=models.PositiveSmallIntegerField(default=6)),
        migrations.AddField(model_name="theftreportsetting", name="renewal_price_toman", field=models.DecimalField(decimal_places=2, default=150000, max_digits=14)),
        migrations.AddField(model_name="theftreportsetting", name="renewal_reminder_days_before", field=models.PositiveSmallIntegerField(default=7)),
        migrations.AddField(model_name="theftreportsetting", name="renewal_sms_enabled", field=models.BooleanField(default=True)),
        migrations.AddField(model_name="theftreportsetting", name="terms_text", field=models.TextField(default="ثبت‌کننده صحت اطلاعات، مالکیت یا اختیار قانونی خود را تأیید می‌کند. این خدمت فقط یک هشدار اطلاعاتی برای شبکه کاربران ایران فیکس است و جایگزین اعلام رسمی به پلیس یا مراجع قضایی نیست. ایران فیکس یافتن یا بازگرداندن دستگاه را تضمین نمی‌کند. هزینه پرداختی بابت ثبت، پردازش و انتشار هشدار است. اطلاعات هویتی، IMEI و موقعیت تقریبی فقط برای اجرای این خدمت، پیگیری قانونی و جلوگیری از سوءاستفاده پردازش می‌شود. گزارش خلاف واقع می‌تواند غیرفعال و برای رسیدگی قانونی ارائه شود. مالک موظف است پس از پیداشدن دستگاه، درخواست بستن گزارش را اعلام کند. تأیید شماره موبایل و پذیرش این متن به‌عنوان ثبت رضایت الکترونیکی همراه با زمان و نسخه قوانین نگهداری می‌شود.")),
        migrations.AddField(model_name="theftreportsetting", name="terms_version", field=models.CharField(default="1.0", max_length=30)),
        migrations.RunPython(set_theft_price, migrations.RunPython.noop),
        migrations.CreateModel(name="PlatformAnnouncement", fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("title", models.CharField(max_length=180)), ("body", models.TextField(max_length=3000)), ("audience", models.CharField(choices=[("all", "همه پنل‌ها"), ("superadmin", "سوپرادمین"), ("workshop_owner", "مدیران تعمیرگاه"), ("technician", "تعمیرکاران"), ("staff", "کارکنان تعمیرگاه"), ("supplier", "تأمین‌کنندگان"), ("courier", "پیک‌ها"), ("warranty_company", "شرکت‌های گارانتی"), ("individual", "کاربران شخصی")], db_index=True, default="all", max_length=30)), ("starts_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)), ("ends_at", models.DateTimeField(blank=True, db_index=True, null=True)), ("is_active", models.BooleanField(db_index=True, default=True)), ("priority", models.PositiveSmallIntegerField(default=0)), ("action_label", models.CharField(blank=True, max_length=80)), ("action_url", models.CharField(blank=True, max_length=500)), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="created_platform_announcements", to=settings.AUTH_USER_MODEL)), ("organization", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="platform_announcements", to="saas.organization"))], options={"verbose_name": "اطلاع‌رسانی عمومی", "verbose_name_plural": "اطلاع‌رسانی‌های عمومی", "ordering": ["-priority", "-starts_at", "-id"]}),
        migrations.CreateModel(name="PlatformAnnouncementDismissal", fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("dismissed_at", models.DateTimeField(auto_now_add=True)), ("announcement", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="dismissals", to="saas.platformannouncement")), ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="dismissed_platform_announcements", to=settings.AUTH_USER_MODEL))], options={"verbose_name": "مشاهده اطلاع‌رسانی", "verbose_name_plural": "مشاهده‌های اطلاع‌رسانی"}),
        migrations.AddConstraint(model_name="platformannouncementdismissal", constraint=models.UniqueConstraint(fields=("announcement", "user"), name="saas_unique_announcement_dismissal")),
    ]
