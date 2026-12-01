# اجرای ساده مستقیم از VS Code

در نسخه 27.0.90 برای مشاهده سریع پروژه، بدون ساخت `.env` کافی است پس از نصب requirements اجرا کنید:

```powershell
python manage.py runserver
```

از نسخه 27.0.90 این حالت از SQLite استفاده می‌کند اما برای startup سریع دیگر migration یا حساب QA را خودکار نمی‌سازد. آماده‌سازی یک‌باره با `python manage.py prepare_local` و داده‌های QA با `python manage.py prepare_local --qa-workshops --analytics --password 123456` انجام می‌شود. جزئیات در `LOCAL_VSCODE_RUN.md` آمده است.

---

# اجرای لوکال بدون Docker

در PowerShell و از ریشهٔ پروژه اجرا کنید:

```powershell
.\scripts\run_local.ps1 -Setup
```

این فرمان محیط `.venv` را می‌سازد، وابستگی‌ها را نصب می‌کند، دیتابیس محلی SQLite را بدون حذف اطلاعات به‌روز می‌کند و سپس وب‌سرور و Worker محلی را بالا می‌آورد. آدرس پیش‌فرض:

```text
http://127.0.0.1:8000/
```

در اجراهای بعدی نیازی به `-Setup` نیست:

```powershell
.\scripts\run_local.ps1
```

برای انتخاب پورت یا اجرای وب بدون Worker:

```powershell
.\scripts\run_local.ps1 -Port 8009
.\scripts\run_local.ps1 -NoWorker
```

Worker لوکال عمداً پیامک واقعی ارسال نمی‌کند و در حالت `dry-run` کار می‌کند. خروجی آن در پوشهٔ `.local-logs` نوشته می‌شود و با `Ctrl+C` همراه وب‌سرور متوقف می‌شود.
