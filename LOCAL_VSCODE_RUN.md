# اجرای سریع IranFixit 27.0.90 در VS Code

این بسته یک حالت **Standalone Local** دارد تا برای مشاهده و تست رابط کاربری نیاز به Docker، PostgreSQL یا Redis نداشته باشید.

## پیش‌نیاز

Python 3.12 نصب باشد.

## Windows / PowerShell

از نسخه 27.0.90، `runserver` عمداً هیچ migration، seed یا import سنگینی انجام نمی‌دهد. این تغییر برای startup سریع روی Windows و VPS ضعیف است.

### نصب/آماده‌سازی یک‌باره

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py prepare_local
```

اگر پنج تعمیرگاه QA و آمار تعمیرهای قبلی را هم می‌خواهید:

```powershell
python manage.py prepare_local --qa-workshops --analytics --password 123456
```

### اجرای روزمره سریع

```powershell
.\.venv\Scripts\Activate.ps1
python manage.py runserver 8009
```

برای سنجش خالص startup بدون auto-reloader ویندوز:

```powershell
python manage.py runserver 8009 --noreload
```

سپس باز کنید:

```text
http://127.0.0.1:8009/
```

Standalone Local همچنان SQLite را خودکار انتخاب می‌کند و Redis/PostgreSQL چند-tenant را برای این اجرای ساده غیرفعال می‌کند؛ فقط کارهای سنگین setup دیگر به startup روزمره متصل نیستند.

## حساب‌های تست

رمز پیش‌فرض فقط برای حساب QA که برای اولین‌بار ساخته می‌شود:

```text
IranFixit1405!
```

کاربران عمومی:

```text
qa_iranfixit_individual
qa_iranfixit_workshop_owner
qa_iranfixit_technician
qa_iranfixit_supplier
qa_iranfixit_warranty_company
qa_iranfixit_courier
```

کاربران داخل تعمیرگاه اصلی QA از این نسخه فقط چهار نقش عملیاتی دارند:

```text
qa_iranfixit_staff_secretary
qa_iranfixit_staff_technician
qa_iranfixit_staff_accountant
qa_iranfixit_staff_reception
```

### پنج تعمیرگاه QA برای تست چندتعمیرگاهی

با اجرای صریح `prepare_local --qa-workshops`، پنج تعمیرگاه آزمایشی جدا ایجاد می‌شود. هر تعمیرگاه مالک و همین چهار نقش داخلی را دارد و یک پذیرش در مرحله متفاوت گردش کار ثبت می‌شود. رمز همه حساب‌های این پنج تعمیرگاه در اولین ایجاد `123456` است.

الگوی نام کاربری:

```text
qa_iranfixit_shop_1_owner
qa_iranfixit_shop_1_secretary
qa_iranfixit_shop_1_technician
qa_iranfixit_shop_1_accountant
qa_iranfixit_shop_1_reception

... تا shop_5 ...
```

برای اطمینان از اینکه حتی حساب‌های QA موجود نیز یک‌بار روی رمز `123456` قرار بگیرند:

```powershell
python manage.py seed_qa_workshops --count 5 --password 123456 --reset-passwords
```

در اجراهای بعدی `runserver` رمز این حساب‌ها دوباره تغییر نمی‌کند.

سوپرادمین آزمایشی به‌صورت خودکار ساخته نمی‌شود. برای مدیریت پلتفرم، Superadmin واقعی و جدا بسازید:

```powershell
python manage.py bootstrap_superadmin
```

این فرمان نام کاربری، ایمیل، موبایل و رمز را به‌صورت تعاملی می‌گیرد و علاوه بر دسترسی `is_superuser/is_staff`، پروفایل `platform_admin` را هم متصل می‌کند.

از نسخه 27.0.86، اجرای خودکار `runserver` رمز هیچ حساب QA موجود را reset نمی‌کند. اگر عمداً می‌خواهید رمز همه حساب‌های QA موجود را تغییر دهید، باید آن را صریح اجرا کنید:

```powershell
python manage.py create_panel_test_users --password "رمز-جدید" --reset-passwords
```



## تغییرات 27.0.89 در گردش تعمیر

- ساخت کاربر داخلی از پنل تعمیرگاه فقط برای `منشی`، `تعمیرکار داخلی`، `حسابدار` و `پذیرش` انجام می‌شود.
- در «تعمیرکار مسئول هنگام ثبت نتیجه»، فقط مالک پنل و تعمیرکاران داخلی فعال نمایش داده می‌شوند.
- انتخاب حالت پیامک در صفحه تکمیل تعمیر به کنترل سه‌حالته جمع‌وجور تبدیل شده است.
- فهرست «عیب تازه در حین تعمیر» دیگر محدود به ۸۰ مورد اول نیست و همه عیوب فعال، به‌جز عیوبی که از قبل روی همان قبض هستند، قابل جستجو هستند.

## حساب تعمیرگاه سونی تل

فقط با اجرای صریح `prepare_local --reference-workshop`، حساب `09391633608` به‌عنوان مالک تعمیرگاه «سونی تل» ترمیم می‌شود. اگر snapshot همراه پروژه هنوز وارد نشده باشد، پذیرش‌ها، عیب‌ها، فاکتورها و دفتر مالی Legacy یک بار با importer اصلی وارد می‌شوند. اجراهای بعدی completion marker را می‌بینند و داده تکراری نمی‌سازند.

برای ترمیم/اجرای دستی:

```powershell
python manage.py seed_hossein_etesam --force-import
```

## سناریوهای آماده تست

- مشتری: `QA مشتری بدهکار ۴۵۰ هزار`، موبایل `09009994500`؛ برای بررسی کلید و فرم «ثبت دریافت».
- پذیرش: `QA27400001`؛ به `qa_iranfixit_staff_technician` ارجاع شده تا گردش وضعیت تعمیرکار و تأیید نهایی تعمیرگاه بررسی شود.

## نکته مهم درباره .env

حالت ساده بالا فقط وقتی به‌طور خودکار فعال می‌شود که `.env` در ریشه پروژه نداشته باشید. اگر `.env` production/Docker دارید، آن را موقتاً rename کنید یا با دستور زیر حالت Standalone را صریح فعال کنید:

```powershell
$env:IRANFIXIT_LOCAL_STANDALONE="true"
python manage.py runserver
```

Production همچنان PostgreSQL و django-tenants را اجباری می‌کند و این fallback امنیت production را تغییر نمی‌دهد.

## اجرای اسکریپت آماده Windows

روش قبلی پروژه نیز حفظ شده است:

```powershell
.\scripts\run_local.ps1 -Setup
```

در اجراهای بعدی:

```powershell
.\scripts\run_local.ps1
```

## 27.0.78 technician workflow QA

For the end-to-end technician workflow use:

- username: `qa_iranfixit_technician`
- password: `IranFixit1405!`

The bare local `runserver` bootstrap connects this account to the QA workshop and assigns a synthetic repair. The technician can register real work costs and send a proposed final state back to the workshop; the workshop then adds its margin and confirms the final state.

When running on a non-default port such as 8009, local callback/public URLs now follow that runserver port automatically.

## 27.0.80: هیرو، فرم‌های موبایل و خروج خودکار

بعد از ارتقا به 27.0.80 یک migration جدید برای اسلایدهای هیرو اجرا می‌شود:

```powershell
python manage.py migrate
```

سوپرادمین می‌تواند در `/saas-admin/platform-settings/` تصاویر هیرو صفحه اصلی را اضافه، فعال/غیرفعال یا حذف کند. سه تصویر سه‌بعدی SVG سبک به‌صورت پیش‌فرض seed می‌شوند و تصویر آپلودی سوپرادمین جایگزین آن‌ها می‌شود.

تمام نشست‌های احرازهویت‌شده پس از 60 دقیقه عدم فعالیت واقعی خارج می‌شوند. برای تغییر زمان:

```powershell
$env:IRANFIXIT_IDLE_LOGOUT_SECONDS="3600"
python manage.py runserver 8009
```

## 27.0.81: حسابداری، چک و تمدید اشتراک

بعد از Overwrite نسخه 27.0.81 ابتدا migrationها را اجرا کنید:

```powershell
python manage.py migrate
```

سپس برای یک‌بار تطبیق اسناد چک قدیمی و بازسازی فقط مانده‌های مشتق‌شده:

```powershell
python manage.py repair_check_accounting --all-tenants --fix
python manage.py financial_integrity_audit --all-tenants --fix-derived
```

در پایان:

```powershell
python manage.py runserver 8009
```

از 27.0.81 اجرای `runserver` هیچ Superuser موجودی را حذف، غیرفعال یا Reset Password نمی‌کند. اگر ادمین در نسخه قبلی قبلاً حذف شده است، فقط یک‌بار از فرمان زیر استفاده کنید:

```powershell
python manage.py bootstrap_superadmin
```

برای تست یادآوری انقضا بدون ارسال واقعی SMS:

```powershell
python manage.py send_subscription_renewal_reminders --dry-run
```

در Production این بررسی توسط worker دوره‌ای اجرا می‌شود. یک هفته مانده به پایان اشتراک/ماژول، یادآوری idempotent برای مالک پنل ایجاد و در صورت تنظیم بودن سرویس پیامک ارسال می‌شود.

## 27.0.83 migration note
After applying the 27.0.83 overlay run `python manage.py migrate` before starting the server. The release adds finder-reward escrow fields/tables and does not replace `db.sqlite3`.

## 27.0.84: جستجوی هوشمند و واسپاری بین تعمیرگاه‌ها

بعد از Overwrite:

```powershell
python manage.py migrate
python manage.py runserver 8009
```

همکاری با تعمیرگاه دیگر از مسیر `/repairs/outsource/` انجام می‌شود. تعمیرگاه مقصد عضو tenant مبدا نمی‌شود و فقط snapshot فنی همان پرونده واسپاری‌شده را دریافت می‌کند. ثبت‌نام عمومی نقش تعمیرکار نیز از این نسخه حذف شده است.


## 27.0.87: انتخاب خودکار IMEI، قیمت هوشمند و مدیریت Hero

بعد از Overwrite نسخه 27.0.87:

```powershell
python manage.py migrate
python manage.py backfill_repair_analytics
python manage.py runserver 8009
```

`backfill_repair_analytics` برای ساخت آمار مدل/عیب از تعمیرهای قدیمی است و اجرای دوباره آن امن و idempotent است. نتیجه IMEI/TAC که به مدل canonical مخزن مرکزی تطبیق قطعی داشته باشد، در پذیرش برند و مدل را خودکار انتخاب می‌کند. تصاویر Hero از مسیر `/saas-admin/platform-settings/` قابل انتخاب، تعویض، مرتب‌سازی و فعال/غیرفعال‌سازی هستند.


## 27.0.90: startup سریع و حالت کم‌مصرف

- `python manage.py runserver` دیگر migration یا fixture اجرا نمی‌کند.
- setup یک‌باره با `python manage.py prepare_local` انجام می‌شود.
- اسکریپت `scripts/run_local.ps1` نیز فقط با `-Setup` (یا نبودن db.sqlite3) migration اجرا می‌کند.
- صفحه اصلی دیگر در هر درخواست کاتالوگ پلن/ماژول را با `get_or_create` همگام نمی‌کند.
- برای تشخیص کندی auto-reloader در Windows از `--noreload` استفاده کنید.
