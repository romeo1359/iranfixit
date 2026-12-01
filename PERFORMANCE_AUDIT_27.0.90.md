# Performance Audit — IranFixit 27.0.90

## نتیجه بررسی startup

بزرگ‌ترین bottleneck در اجرای مستقیم Local داخل `manage.py` بود. هر `runserver` قبل از شروع وب‌سرور این عملیات را انجام می‌داد:

1. `migrate`
2. `create_panel_test_users`
3. `seed_qa_workshops` برای پنج تعمیرگاه
4. `seed_hossein_etesam`
5. بررسی hash و در صورت نیاز import snapshot Legacy

این رفتار از 27.0.90 به‌صورت پیش‌فرض خاموش است و setup به `prepare_local` منتقل شده است.

اسکن استاتیک ماژول‌ها query دیتابیس در سطح import پیدا نکرد. پروژه فایل‌های view بزرگی دارد و Django autoreloader در Windows باید آن‌ها را scan کند؛ به همین دلیل `--noreload` برای اندازه‌گیری خالص startup پیشنهاد می‌شود.

## bottleneckهای production اصلاح‌شده

### Worker

نسخه قبلی در `sms-worker` هر ۳۰ ثانیه `python manage.py ...` جدید اجرا می‌کرد و Django از ابتدا import می‌شد. در 27.0.90 یک management process پایدار (`run_background_worker`) همه jobها را زمان‌بندی می‌کند.

### Redis

Redis فقط cache / rate-limit / Channels است و منبع داده اصلی نیست. AOF دائمی برای این کاربرد IO و disk اضافی ایجاد می‌کرد. در 27.0.90 persistence خاموش و `maxmemory=96mb` است.

### Docker logs

json-file log بدون سقف می‌تواند روی دیسک 25GB رشد کند. همه سرویس‌ها اکنون `10m × 3` log rotation دارند.

### PostgreSQL

برای 1GB RAM defaults به 24 connection، 96MB shared buffers، 2MB work_mem و 48MB maintenance_work_mem کاهش یافته‌اند. `max_locks_per_transaction=2048` حفظ شده چون migration چند-schema به lock table بزرگ‌تری نیاز دارد.

### صفحه اصلی و context processors

- sync کاتالوگ پلن/ماژول از هر request صفحه اصلی حذف شد.
- SEO links cache شد.
- subscription state/branding در همان request reuse می‌شوند.
- دو query شمارنده پیک به یک aggregate تبدیل شدند.

## مواردی که هنوز باید در سرور واقعی اندازه‌گیری شوند

- latency PostgreSQL و IOPS دیسک VPS
- تعداد tenant/schema واقعی
- رشد media uploads
- queryهای صفحات گزارش/مالی با داده حجیم
- مصرف واقعی Daphne و background worker با `docker stats`

## معیارهای عملی پیشنهادی

Local:

```powershell
Measure-Command { python manage.py check }
python manage.py runserver 8009 --noreload
```

Production:

```bash
docker stats --no-stream
docker compose ps
df -h
docker system df
docker compose logs --tail=100 web sms-worker
```

برای VPS 1GB، swap حداقل 1GB به‌عنوان حاشیه امن deployment توصیه می‌شود؛ اگر سرویس در حالت عادی دائماً روی swap است، باید query/process مصرف‌کننده اصلاح شود و افزایش swap راه‌حل اصلی نیست.
