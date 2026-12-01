# نصب IranFixit روی سرور جدید

این نصب‌کننده برای Ubuntu/Debian تازه طراحی شده و Docker، PostgreSQL، Redis، Nginx، migrationها، فایل‌های static، SSL و حساب سوپرادمین را آماده می‌کند. نصب باید با کاربر `root` و در یک ترمینال تعاملی انجام شود.

## اجرای مستقیم از GitHub خصوصی

این مخزن private است؛ بنابراین لینک `raw.githubusercontent.com` بدون احراز هویت عمداً `404` می‌دهد. ابتدا در GitHub یک fine-grained personal access token فقط برای همین مخزن و با مجوز `Contents: Read` بسازید. سپس روی سرور اجرا کنید:

```bash
read -rsp "GitHub read-only token: " GITHUB_TOKEN; echo
export GITHUB_TOKEN
bash <(printf 'header = "Authorization: Bearer %s"\nheader = "Accept: application/vnd.github.raw+json"\nheader = "X-GitHub-Api-Version: 2022-11-28"\n' "$GITHUB_TOKEN" | curl -fsSL -K - 'https://api.github.com/repos/romeo1359/iranfixit/contents/scripts/install_new_server.sh?ref=main')
unset GITHUB_TOKEN
```

توکن در تاریخچه shell یا آرگومان `curl` قرار نمی‌گیرد؛ `curl` آن را از ورودی استاندارد می‌خواند و نصب‌کننده نیز برای clone خصوصی از `GIT_ASKPASS` موقت استفاده می‌کند. فایل موقت فقط شامل منطق دریافت توکن از environment است و خود توکن داخل فایل نوشته نمی‌شود.

اگر بعداً مخزن public شد، فرمان کوتاه زیر نیز کار می‌کند:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/romeo1359/iranfixit/main/scripts/install_new_server.sh)
```

استفاده از process substitution باعث می‌شود ورودی ترمینال برای پرسش‌های نصب‌کننده، به‌ویژه رمز سوپرادمین، باز بماند.

## اطلاعاتی که نصب‌کننده می‌پرسد

- مخزن و branch؛ پیش‌فرض مخزن رسمی و branch برابر `main` است.
- مسیر نصب؛ پیش‌فرض `/opt/iranfixit/app` است.
- آدرس اصلی سایت؛ این مقدار اجباری است و می‌تواند به‌شکل `example.com` یا `https://example.com` وارد شود.
- نام کاربری، ایمیل و موبایل سوپرادمین.
- رمز سوپرادمین و تکرار آن؛ رمز نمایش داده نمی‌شود و باید حداقل ۱۲ نویسه باشد.
- آماده‌بودن DNS در Cloudflare و صدور SSL رایگان Let's Encrypt.

رمز سوپرادمین در آرگومان فرمان، تاریخچه shell، فایل Git یا خروجی نصب نوشته نمی‌شود و از ورودی استاندارد به فرمان ساخت سوپرادمین تحویل داده می‌شود.

## تنظیم Cloudflare و DNS

نصب‌کننده IP عمومی سرور و جدول رکوردهای لازم را قبل از نصب نمایش می‌دهد. الگوی پیشنهادی:

| Type | Name | Target | Proxy status هنگام صدور SSL |
|---|---|---|---|
| A | `@` | IP عمومی سرور | DNS only |
| CNAME | `www` | `@` | DNS only |
| A | `*` | IP عمومی سرور | DNS only |

پورت‌های TCP شمارهٔ ۸۰ و ۴۴۳ باید از اینترنت به سرور باز باشند. پس از صدور گواهی origin می‌توان Proxy کلودفلر را فعال و حالت `SSL/TLS` را روی `Full (strict)` گذاشت.

نصب‌کننده این آدرس‌ها را در Nginx، Django و گواهی SSL ثبت می‌کند:

- دامنهٔ اصلی و `www`
- `user`، `admin`، `workshop` و `staff`
- `technician`، `supplier`، `courier` و `warranty`
- `pay`، `api`، `panel` و `my`

پیش از تماس با Let's Encrypt، resolve شدن تک‌تک این hostnameها کنترل می‌شود. اگر DNS آماده نباشد، صدور SSL متوقف می‌شود تا محدودیت درخواست‌های Let's Encrypt بی‌دلیل مصرف نشود.

## بررسی پس از نصب

```bash
cd /opt/iranfixit/app
docker compose ps
docker compose exec -T web python manage.py check --deploy
docker compose exec -T web python scripts/diagnose.py
curl -I https://example.com/health/
```

ورود سوپرادمین:

```text
https://admin.example.com/saas-admin/login/
```

## نکات عملیاتی

- این اسکریپت فقط برای سرور تازه است و اگر مسیر نصب از قبل وجود داشته باشد متوقف می‌شود.
- دیتابیس و فایل‌های رسانه‌ای داخل volumeهای مستقل Docker قرار می‌گیرند و در Git یا ZIP برنامه نیستند.
- فایل `.env` با مجوز محدود ساخته می‌شود. از آن و دیتابیس به‌شکل امن بکاپ بگیرید.
- تنظیمات سرویس پیامک مرکزی پس از نصب از بخش سوپرادمین انجام می‌شود.
- برای مشاهده لاگ‌ها از `docker compose logs --tail=200 web sms-worker analytics-worker` استفاده کنید.

## پروفایل پیشنهادی برای VPS با 1GB RAM و 25GB Disk (از 27.0.90)

نسخه 27.0.90 تنظیمات Docker را برای VPS کوچک محافظه‌کارتر می‌کند:

- PostgreSQL به‌صورت پیش‌فرض با `max_connections=24`، `shared_buffers=96MB`، `work_mem=2MB` و `maintenance_work_mem=48MB` اجرا می‌شود.
- `ASGI_THREADS=4` و `CHANNEL_CAPACITY=500` از رشد بی‌دلیل thread/channel روی میزبان کم‌حافظه جلوگیری می‌کند.
- Redis فقط برای cache/channel استفاده می‌شود؛ AOF/ذخیره دائمی غیرفعال است و حافظه آن روی 96MB محدود می‌شود.
- Docker JSON logs برای هر سرویس rotate می‌شوند (`10MB × 3` به‌صورت پیش‌فرض) تا دیسک 25GB با log پر نشود.
- `sms-worker` به‌جای بالا آوردن یک Django process تازه در هر 30 ثانیه، یک process پایدار `run_background_worker` دارد.

مقادیر قابل override در `.env`:

```dotenv
POSTGRES_MAX_CONNECTIONS=24
POSTGRES_SHARED_BUFFERS=96MB
POSTGRES_EFFECTIVE_CACHE_SIZE=256MB
POSTGRES_WORK_MEM=2MB
POSTGRES_MAINTENANCE_WORK_MEM=48MB
REDIS_MAXMEMORY=96mb
ASGI_THREADS=4
CHANNEL_CAPACITY=500
BACKGROUND_WORKER_INTERVAL=30
DOCKER_LOG_MAX_SIZE=10m
DOCKER_LOG_MAX_FILES=3
```

برای سرور 1GB داشتن swap حداقل 1GB توصیه می‌شود تا spikeهای migration/collectstatic باعث OOM ناگهانی نشوند. Swap جای RAM را نمی‌گیرد و نباید مشکل query کند را پنهان کند؛ فقط حاشیه امن deployment است.

بعد از ارتقا، وضعیت مصرف را بررسی کنید:

```bash
cd /opt/iranfixit/app
docker compose up -d --build
docker compose ps
docker stats --no-stream
df -h
docker system df
```

اگر از نسخه‌ای می‌آیید که Redis AOF را روی volume `iranfixit_redis_data` ذخیره می‌کرد، volume قدیمی دیگر لازم نیست. حذف آن اختیاری است و فقط وقتی سرویس‌های ایران فیکسیت متوقف‌اند انجام شود؛ **هرگز `docker compose down -v` نزنید چون volume PostgreSQL را هم حذف می‌کند**:

```bash
docker compose stop web sms-worker analytics-worker redis
docker compose rm -f redis
docker volume rm iranfixit_redis_data || true
docker compose up -d
```

این volume فقط cache/channel قدیمی است و حذف آن به دیتابیس PostgreSQL یا media دست نمی‌زند.
