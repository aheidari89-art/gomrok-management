# گزارش آزمون نسخه 0.6.21

تاریخ اجرا: 2026-12-26. همه داده‌های این آزمون‌ها ساختگی و در پوشه موقت بوده‌اند؛ دیتابیس اصلی کاربر و سرویس‌های روی پورت 8000 دست‌نخورده ماندند.

## ۱. تست‌های خودکار بک‌اند

فرمان: `cd backend && PYTHONPATH=. ./.venv/Scripts/python.exe -m pytest -q`

- نتیجه: **۱۵۱ تست پاس** در ۳۴۹٫۶۴ ثانیه (۱ هشدار deprecation مربوط به `httpx` در `TestClient`).
- تست‌های امنیتی production در `backend/tests/test_production_security.py` اضافه شدند: رد کلید JWT نمونه (`CHANGE_ME`)، الزام PostgreSQL در production، بسته بودن `/docs`، `/redoc` و `/openapi.json` در production. اجرای هدفمند `test_production_security.py` + `test_system.py`: **۳۷ تست پاس**.
- پوشش تست‌های پیشین و جدید: ورود و نقش‌ها، پرونده‌ها و هزینه‌ها، واریزی‌ها، حساب‌ها و صورتحساب بانکی، ایمپورت Excel/CSV/PDF، مغایرت‌گیری بانکی، بسته‌های حسابداری و انتقال، سن بدهی و پیگیری مطالبات، سود و زیان پرونده، داشبورد، سلامت داده، جست‌وجوی سراسری و فیلتر ذخیره‌شده، گزارش تفکیکی، پشتیبان و بازیابی، امنیت و زمان‌های SQLite.

## ۲. فرانت‌اند

- `npm test` در `frontend`: **۴ فایل، ۲۰ تست پاس**.
- `npx tsc --noEmit -p .`: پاس.
- `npm run build` در مرحله ساخت ویندوز: پاس (Vite: `✓ built in 5.38s`).

## ۳. مایگریشن و ارتقای دیتابیس

- **SQLite Alembic:** دیتابیس موقت از صفر تا `0011_batch_item_bank_account` و سپس تا `0018_saved_search_filters (head)` ارتقا یافت؛ هر دو مرحله موفق بودند.
- **کپی دیتابیس واقعی دسکتاپ:** از `backend/dev_gomrok.sqlite3` کپی موقت گرفته شد (فایل اصلی دست‌نخورده). اجرای برنامه در حالت development با `create_all` و `schema_guards`:
  - تعداد پرونده‌ها قبل و بعد: **۸ → ۸**.
  - همه جدول‌ها و ستون‌های مدل‌های ORM موجود بودند؛ جدول‌های جدید `receivable_followups`، `bank_reconciliations` و `saved_search_filters` ساخته شدند.
  - `/api/health` و ورود `admin/admin` روی کپی: ۲۰۰؛ گزارش‌های `case-breakdown`، `receivables-aging`، `data-health`، `bank-accounts` و `search`: همه ۲۰۰.
- **PostgreSQL 16.2 واقعی:** روی سرور موقت PostgreSQL 16.2 (باینری pgserver 0.1.4، بدون Docker، روی `127.0.0.1:55432` و پوشه temp) اجرا شد:
  - **ارتقای کامل از صفر:** `alembic upgrade head` از `0001_initial` تا `0018_saved_search_filters (head)` موفق شد؛ اجرای دوباره `upgrade head` هم بدون خطا بود.
  - **آزمون واقعی 0012 تا 0018:** دیتابیس به `0011_batch_item_bank_account` برگشت و سپس 0012 تا 0018 اجرا شد. اجرای اول در 0013 با خطای PostgreSQL `type "datetime" does not exist` شکست خورد، چون `schema_guards.py` برای ستون‌های `export_batches` نوع `DATETIME` تولید می‌کرد. اصلاح شد: در PostgreSQL نوع `DATETIME` به `TIMESTAMP WITH TIME ZONE` تبدیل می‌شود و ستون `truck_cases.sent_to_pc` با `BOOLEAN NOT NULL DEFAULT FALSE` ساخته می‌شود. اجرای دوم همه 0012 تا 0018 موفق شد و نسخه نهایی `0018_saved_search_filters (head)` بود. یک ردیف موجود در `truck_cases` هم در 0014 مقدار `false` گرفت.
  - **بررسی ساختار و رفتار:** ستون‌های `bank_lines.truck_case_id`، ستون‌های انتقال/تأیید `export_batches` (با نوع `timestamp with time zone`)، `truck_cases.sent_to_pc` و جدول‌های `receivable_followups`، `bank_reconciliations` و `saved_search_filters` ساخته شدند. قیدها و ایندکس‌ها درست بودند: `uq_bank_reconciliations_expense`، ایندکس `ix_bank_reconciliations_line` (به‌جای یکتایی قبلی خط)، `ix_saved_search_filters_user_id`، کلید یکتای `(user_id, name)` و `ON DELETE CASCADE` برای فیلترهای کاربر. در تست SQL، دو مغایرت برای یک خط بانکی پذیرفته شد، مغایرت تکراری برای یک هزینه رد شد، نام تکراری فیلتر برای یک کاربر رد شد و حذف کاربر فیلتر او را حذف کرد.
  - **SQLite:** چرخه `0011 → 0018` روی فایل موقت SQLite هم پس از اصلاح پاس شد؛ نوع‌ها در SQLite دست‌نخورده (`DATETIME`) ماندند.
  - **محدودیت:** این آزمون فقط مایگریشن و قیدهای PostgreSQL 16.2 را پوشش می‌دهد؛ اجرای کامل API روی PostgreSQL، PostgreSQL 18 (CI)، Docker Compose و آزمون بار اجرا نشد.

## ۴. بازبینی امنیتی سریع

- در production مسیرهای `/docs`، `/redoc` و `/openapi.json` بسته‌اند و پاسخ ریشه هم لینک docs را برنمی‌گرداند؛ با تست خودکار بررسی شد.
- کلید JWT شامل `CHANGE_ME`، `CHANGE_THIS`، `REPLACE_WITH` یا `change-me` در production رد می‌شود.
- `scripts/start_windows.bat` علاوه بر `REPLACE_WITH`، مقدار `CHANGE_ME` در `.env` را هم رد می‌کند.
- در `deployment/nginx/default.conf` هدر `Cache-Control` مسیرهای `/`، `/sw.js` و `/manifest.webmanifest` با `expires -1;` جایگزین شد تا هدرهای امنیتی server block (CSP/HSTS و...) حذف نشوند.
- حساب پیش‌فرض `admin/admin` طبق قرارداد `AGENTS.md` عمداً دست‌نخورده ماند. این یک ریسک شناخته‌شده است و در استقرار واقعی باید بلافاصله رمز آن تغییر کند.

## ۵. پشتیبان

- `sh scripts/test_backup_integrity.sh` پاس شد: رمزگذاری AES/PBKDF2، رمزگشایی، بررسی HMAC و تشخیص دست‌کاری بایت فایل ساختگی.
- تمرین بازیابی واقعی PostgreSQL (`restore_backup.sh` با `pg_dump`/`psql`) در این دور اجرا نشد.

## ۶. بسته ویندوز و آزمون نسخه بسته‌بندی‌شده

- `scripts/build_windows.bat` با موفقیت کامل شد (exit 0): PyInstaller 6.22.3، `npm install`، `npm run build`، electron-builder و NSIS.
- `pypdf` با `collect_all('pypdf')` در بسته قرار گرفت (`_internal/pypdf`، نسخه 5.9.0).
- `verify_windows_backend.cjs` و `verify_windows_installer.cjs` پاس شدند.
- خروجی‌ها: `frontend/release/Gomrok-Management-0.6.21-Setup.exe` (۱۳۲٬۹۷۳٬۶۰۱ بایت) و `backend/dist/gomrok-backend/gomrok-backend.exe` (۲۲٬۴۵۳٬۹۲۸ بایت)؛ `latest.yml` نسخه `0.6.21` را نشان می‌دهد.
- آزمون `gomrok-backend.exe` بسته‌بندی‌شده روی کپی دیتابیس موقت ۶۰ پرونده‌ای (۳۰۰ هزینه، ۶۰ واریزی، ۶۰ ردیف بانکی، ۱۵ مغایرت) در حالت development:
  - نسخه پاسخ ریشه `0.6.21`؛ ورود `admin/admin` و ۱۵ مسیر پنل/گزارش/جست‌وجو/انتقال همه ۲۰۰؛ `/api/sync/bootstrap` با ۶۰ پرونده ۲۰۰.
  - خروجی Excel و PDF گزارش‌ها معتبر بود: `case-breakdown` xlsx (۲۲۱ms) و pdf (۳۹۹ms)، `bank-accounts` xlsx (۴۰۶ms) و pdf (۱۵٬۵۲۷ms)، `receivables-aging` xlsx (۲۳۸ms).
  - ایمپورت PDF بانکی: پیش‌نمایش `format=pdf` با ۲ ردیف معتبر و ۰ خطا؛ ذخیره با `imported_count=2`؛ ارجاع‌های `REF-PDF-1` و `REF-PDF-2` در ردیف‌های بانکی پیدا شدند.
  - مغایرت‌گیری: گزارش ۲۰۰ و `auto-match` ۲۰۰؛ انتقال/تحویل: `/api/transfer/batches` ۲۰۰.
- **انجام‌نشده:** نصب واقعی فایل Setup روی سیستم کاربر، اجرای رابط Electron/نصب‌کننده، و آزمون UI بسته‌بندی‌شده. APK اندروید هم در این دور ساخته نشد.

## ۷. خط پایه سرعت (SQLite محلی)

محیط اندازه‌گیری: بک‌اند منبع (نه exe) با `uvicorn` تک‌worker روی `127.0.0.1:8768`، بدون Nginx/TLS، دیتابیس موقت SQLite با **۲۰۰۰ پرونده، ۱۰٬۰۰۰ هزینه، ۲۰۰۰ واریزی، ۸۰۰ ردیف بانکی و ۲۰۰ مغایرت**. برای خواندن‌ها میانه ۳ اجرا و برای خروجی‌ها اجرای مشخص‌شده در جدول ثبت شد.

| مسیر | میانه (میلی‌ثانیه) | حجم پاسخ (بایت) |
|---|---:|---:|
| `/api/health` | ۳٫۹ | ۱۰۳ |
| `/api/cases?limit=100` | ۸۵٫۹ | ۹۵٬۴۳۷ |
| `/api/sync/bootstrap` | ۹۱۷٫۵ | ۱٬۸۷۰٬۸۴۱ |
| `/api/reports/dashboard` | ۷۴۹٫۴ | ۱٬۹۷۲ |
| `/api/reports/case-breakdown` | ۲۱۵٫۲ | ۱٬۳۸۰ |
| `/api/reports/receivables-aging` | ۵۱۳٫۱ | ۹۳۷٬۵۹۱ |
| `/api/reports/bank-accounts` | ۱٬۰۲۸٫۷ | ۱٬۷۸۱٬۲۷۷ |
| `/api/reports/bank-reconciliation` | ۱٬۹۰۳٫۹ | ۳٬۷۹۹٬۳۴۴ |
| `/api/reports/data-health` | ۷۳۴٫۱ | ۱٬۰۲۷ |
| `/api/search?q=CASE-1405-00` | ۲٬۴۱۸٫۵ | ۲۰۳٬۹۹۸ |
| `case-breakdown/export.xlsx` | ۷۵۲٫۸ | ۳۲٬۳۵۴ |
| `case-breakdown/export.pdf` | ۶۰۴٫۰ | ۲۹٬۸۶۸ |
| `bank-accounts/export.xlsx` | ۴٬۲۷۷٫۸ (۲ اجرا) | ۳۲۳٬۵۴۲ |
| `receivables-aging/export.xlsx` | ۲٬۷۳۲٫۷ (۱ اجرا) | ۲۰۶٬۷۵۶ |
| `bank-accounts/export.pdf` | ۸٬۶۹۶ (۳۲۵ صفحه) | ۹۳۲٬۷۵۹ |
| `receivables-aging/export.pdf` | ۳٬۹۵۰ (۱۳۷ صفحه) | ۴۵۷٬۷۸۸ |

دو ردیف PDF در جدول، نتیجهٔ اندازه‌گیری مستقیم HTTP پس از بهینه‌سازی روی همان دیتابیس ۲۰۰۰ پرونده‌ای است. پیش از بهینه‌سازی، همین دو خروجی بیش از ۲۰ ثانیه timeout می‌دادند و خروجی حساب‌های بانکی در اجرای جداگانه بیش از ۱۲۰ ثانیه طول کشیده بود.

بهینه‌سازی انجام‌شده در `backend/app/services/reports_pdf.py`: کش کردن شکل‌دهی متن و عرض متن‌ها، رد کردن متن‌های ASCII از reshaper، تبدیل سلول‌های جدول به متن شکل‌داده‌شدهٔ آماده (با شکستن خط از پیش محاسبه‌شده) و canvas گزارش که bidi و اندازه‌گیری دوباره را برای متن آماده انجام نمی‌دهد.

گلوگاه‌های باقی‌مانده در این خط پایه:

1. **PDF گزارش حساب‌های بانکی:** با وجود بهبود بزرگ، هنوز سنگین‌ترین خروجی است (۸٫۷ ثانیه برای ۴۸۰۰ ردیف و ۳۲۵ صفحه). PDF سن بدهی با ۱۳۷ صفحه حدود ۴ ثانیه طول می‌کشد.
2. **گزارش‌های بدون صفحه‌بندی:** خروجی‌های `bank-reconciliation` (۳٫۸ مگابایت) و `receivables-aging` (۹۳۸ کیلوبایت) همه ردیف‌ها را یک‌جا برمی‌گردانند و در حافظه می‌سازند.
3. **جست‌وجوی سراسری:** `/api/search` با ۲٫۴ ثانیه کندترین مسیر خواندنی است (جست‌وجوی متنی روی چند جدول).
4. **همگام‌سازی اولیه:** `/api/sync/bootstrap` حدود ۰٫۹ ثانیه و ۱٫۸۷ مگابایت برای ۵۰۰ پرونده برمی‌گرداند؛ با رشد داده‌ها بزرگ‌تر می‌شود.

این اعداد فقط خط پایه SQLite محلی و داده ساختگی‌اند و ادعای سرعت production یا PostgreSQL نیستند.

## ۸. آزمون‌هایی که در این دور انجام نشدند

- اجرای کامل API روی PostgreSQL واقعی، PostgreSQL 18 (CI)، Docker Compose، Nginx با TLS و آزمون بار/هم‌زمانی چند worker.
- تمرین بازیابی مخرب روی PostgreSQL واقعی.
- نصب و اجرای واقعی نصب‌کننده ویندوز روی سیستم کاربر و رابط Electron.
- APK اندروید، دستگاه فیزیکی و PWA.
- Playwright/axe و آزمون end-to-end مرورگر. (پیش‌تر در همین نسخه، صفحه گزارش تفکیکی در مرورگر واقعی بررسی شده بود، اما در این دور تکرار نشد.)
