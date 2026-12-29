# گزارش آزمون نسخه 0.6.21

آخرین به‌روزرسانی: 2026-12-28. همه داده‌های این آزمون‌ها ساختگی و در پوشه موقت بوده‌اند؛ دیتابیس اصلی کاربر و سرویس‌های روی پورت 8000 دست‌نخورده ماندند.

## ۱. تست‌های خودکار بک‌اند

فرمان: `cd backend && PYTHONPATH=. ./.venv/Scripts/python.exe -m pytest -q --tb=short -p no:warnings`

- نتیجه آخرین اجرای کامل: **۲۵۷ تست پاس و ۴ تست skip** از ۲۶۱ تست در ۵۷۵٫۹۳ ثانیه. تست‌های PostgreSQL واقعی بدون `GOMROK_TEST_POSTGRES_URL` skip می‌شوند.
- تست `test_tenant_automatic_backup_uses_its_own_settings` در `tests/test_multi_system.py` اصلاح شد تا نام پشتیبان هر tenant را با پیشوند `Gomrok-Backup-{slug}-` پیدا کند و به ثانیهٔ مشترک با پشتیبان اصلی وابسته نباشد. این اصلاح در همین شمارش تست آمده است.
- پوشش: ورود و نقش‌ها، پرونده‌ها و هزینه‌ها، واریزی‌ها، حساب‌ها و صورتحساب بانکی، ایمپورت Excel/CSV/PDF، مغایرت‌گیری بانکی، بسته‌های حسابداری و انتقال، سن بدهی و پیگیری مطالبات، سود و زیان پرونده، داشبورد، سلامت داده، جست‌وجوی سراسری و فیلتر ذخیره‌شده، گزارش تفکیکی، پشتیبان و بازیابی، امنیت آپلود و نوع واقعی فایل‌ها، CSP و تنظیمات production، جداسازی سیستم‌ها، عناوین قابل ویرایش هر سیستم، و هماهنگی CI و اسکن ایمیج‌ها.

## ۲. فرانت‌اند

- `npm test` در `frontend`: **۵ فایل، ۲۶ تست پاس** (شامل تست‌های کش و ترجمهٔ عناوین هر سیستم و آزمون‌های `labels.test.ts`).
- `npm run build` (`tsc -b && vite build`): پاس.
- `npm run electron:dist`: پاس؛ نصب‌کنندهٔ NSIS ساخته شد و هوک‌های بسته‌بندی بک‌اند را تأیید کردند (جزئیات در بخش ۶).

## ۳. مایگریشن و ارتقای دیتابیس

- **SQLite:** تست‌های خودکار migration روی SQLite پاس می‌شوند. آخرین migration `0025_query_indexes` است که ایندکس‌های ترکیبی کوئری‌های داغ و همگام‌سازی افزایشی را می‌سازد. migrationهای پیش از آن: `0021_system_labels` (جدول `system_labels` و عناوین پیش‌فرض)، `0022_global_username_uniqueness` (یکتایی نام کاربری در همه سیستم‌ها)، `0023_scale_infrastructure` (شمارنده‌های rate limit و صف کارهای سنگین خروجی) و `0024_report_summaries` (خلاصه‌های از پیش محاسبه‌شده گزارش‌ها).
- **PostgreSQL:** کار CI «Database migrations (PostgreSQL)» در `.github/workflows/ci.yml` با سرویس `postgres:16` ارتقای migration و ساخت دیتابیس سیستم جدید را با `tests/test_postgres_multi_system.py` اجرا می‌کند. این کار در اجرای CI روی PR #122 پاس شد. این تست‌ها در این محیط بدون `GOMROK_TEST_POSTGRES_URL` skip شدند.
- **انجام‌نشده در این محیط:** اجرای کامل API روی PostgreSQL واقعی، بررسی سازگاری runtime و رقابت هم‌زمان چند worker. این موارد باید در staging تأیید شوند.

## ۴. بازبینی امنیتی سریع

- در production مسیرهای `/docs`، `/redoc` و `/openapi.json` بسته‌اند و پاسخ ریشه هم لینک docs را برنمی‌گرداند؛ با تست خودکار بررسی شد.
- کلید JWT شامل `CHANGE_ME`، `CHANGE_THIS`، `REPLACE_WITH` یا `change-me` در production رد می‌شود.
- `scripts/start_windows.bat` علاوه بر `REPLACE_WITH`، مقدار `CHANGE_ME` در `.env` را هم رد می‌کند.
- در `deployment/nginx/default.conf` هدر `Cache-Control` مسیرهای `/`، `/sw.js` و `/manifest.webmanifest` با `expires -1;` جایگزین شد تا هدرهای امنیتی server block (CSP/HSTS و...) حذف نشوند.
- تست‌های امنیتی جدید بررسی نوع واقعی فایل‌های آپلودشده (PNG/PDF/XLSX/CSV)، محدودیت حجم بدنه، مسیر ذخیره‌سازی، CSP در Nginx و FastAPI و تنظیمات production را پوشش می‌دهند.
- حساب پیش‌فرض `admin/admin` طبق قرارداد `AGENTS.md` عمداً دست‌نخورده ماند. این یک ریسک شناخته‌شده است و در استقرار واقعی باید بلافاصله رمز آن تغییر کند.

## ۵. پشتیبان و بازیابی

- `sh scripts/test_backup_integrity.sh` پاس شد: رمزگذاری AES/PBKDF2، رمزگشایی، بررسی HMAC و تشخیص دست‌کاری بایت فایل ساختگی.
- تست‌های `test_backup_scripts.py`، `test_backup_encryption.py` و `test_backup_restore.py` رمزگذاری، دست‌کاری، کپی offsite و بازیابی با `pg_dump`/`psql` ساختگی را پوشش می‌دهند.
- workflow تمرین بازیابی PostgreSQL 16 در `.github/workflows/backup-drill.yml` تعریف شده است. در اجرای CI روی PR #122، این تمرین در مرحلهٔ `Restore from the backup` شکست خورد: خروجی `pg_dump` جدید پارامتر `transaction_timeout` را دارد که PostgreSQL 16 سرویس تمرین آن را نمی‌شناسد (`unrecognized configuration parameter \"transaction_timeout\"`). این ناسازگاری نسخهٔ ابزار پشتیبان با سرور مقصد باید رفع و تمرین دوباره اجرا شود. بازیابی destructive روی PostgreSQL واقعی در این محیط اجرا نشد و باید در staging هم انجام شود.

## ۶. بسته ویندوز و آزمون نسخه بسته‌بندی‌شده

- `npm run electron:dist` در `frontend` با موفقیت کامل شد (exit 0): build فرانت‌اند، Electron 45.8.2، electron-builder 26.18.0 و NSIS.
- هوک‌های `beforePack`/`afterPack` در `frontend/electron-builder.hooks.cjs` بک‌اند بسته‌بندی‌شده را در `release/win-unpacked/resources/backend` تأیید کردند.
- خروجی‌ها: `frontend/release/Gomrok-Management-0.6.21-Setup.exe` (حدود ۱۶۰ مگابایت)، فایل `.blockmap`، و `gomrok-backend.exe` (حدود ۲۲ مگابایت) همراه پوشهٔ `_internal` در `resources/backend`.
- **انجام‌نشده:** نصب واقعی فایل Setup روی سیستم کاربر، اجرای رابط Electron و آزمون UI بسته‌بندی‌شده. نصب‌کننده امضای کد ندارد. APK اندروید در این دور ساخته نشد.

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
| `receivables-aging/export.pdf` | ۳٬۹۵۰ (۱۳۷صفحه) | ۴۵۷٬۷۸۸ |

دو ردیف PDF در جدول، نتیجهٔ اندازه‌گیری مستقیم HTTP پس از بهینه‌سازی روی همان دیتابیس ۲۰۰۰ پرونده‌ای است. پیش از بهینه‌سازی، همین دو خروجی بیش از ۲۰ ثانیه timeout می‌دادند و خروجی حساب‌های بانکی در اجرای جداگانه بیش از ۱۲۰ ثانیه طول کشیده بود.

بهینه‌سازی انجام‌شده در `backend/app/services/reports_pdf.py`: کش کردن شکل‌دهی متن و عرض متن‌ها، رد کردن متن‌های ASCII از reshaper، تبدیل سلول‌های جدول به متن شکل‌داده‌شدهٔ آماده (با شکستن خط از پیش محاسبه‌شده) و canvas گزارش که bidi و اندازه‌گیری دوباره را برای متن آماده انجام نمی‌دهد.

گلوگاه‌های باقی‌مانده در این خط پایه:

1. **PDF گزارش حساب‌های بانکی:** با وجود بهبود بزرگ، هنوز سنگین‌ترین خروجی است (۸٫۷ ثانیه برای ۴۸۰۰ ردیف و ۳۲۵ صفحه). PDF سن بدهی با ۱۳۷ صفحه حدود ۴ ثانیه طول می‌کشد.
2. **گزارش‌های بدون صفحه‌بندی:** خروجی‌های `bank-reconciliation` (۳٫۸ مگابایت) و `receivables-aging` (۹۳۸ کیلوبایت) همه ردیف‌ها را یک‌جا برمی‌گردانند و در حافظه می‌سازند.
3. **جست‌وجوی سراسری:** `/api/search` با ۲٫۴ ثانیه کندترین مسیر خواندنی است (جست‌وجوی متنی روی چند جدول).
4. **همگام‌سازی اولیه:** `/api/sync/bootstrap` حدود ۰٫۹ ثانیه و ۱٫۸۷ مگابایت برای ۵۰۰ پرونده برمی‌گرداند؛ با رشد داده‌ها بزرگ‌تر می‌شود.

این اعداد فقط خط پایه SQLite محلی و داده ساختگی‌اند و ادعای سرعت production یا PostgreSQL نیستند.

## ۸. آزمون‌های انجام‌نشده در این محیط و وضعیت CI

آزمون‌های زیر در این محیط اجرا نشدند. وضعیت CI آخرین اجرای روزانه روی `main` (۷۲۹۶۰۴۷) و آخرین اجرای PR #122 کوتاه آمده است، جزئیات در `docs/known_limitations.md`.

- **اجرای کامل API روی PostgreSQL واقعی، Redis، Docker Compose و Nginx با TLS:** در این محیط انجام نشد. در CI روی PR #122، کار «Database migrations (PostgreSQL)» پاس شد؛ کار «Docker images» در آخرین اجرا روی `00df171` شکست خورد، چون این راه‌اندازی `docker/setup-buildx-action` برای ایمیج `api` از Docker Hub بازداشت `moby/buildkit` را رد کرد و ساخت این ایمیج اجرا نشد (ایمیج‌های `web` و `backup` پاس شدند)؛ اما کار «Docker deployment (rate limit behind nginx)» شکست خورد چون `BACKUP_OFFSITE_PATH` برای Compose تنظیم نشده بود. آزمون بار و هم‌زمانی چند worker هنوز انجام نشده و باید در staging انجام شود.
- **تمرین بازیابی مخرب روی PostgreSQL واقعی:** باید در staging انجام شود. کار CI «PostgreSQL backup and restore drill» در مرحلهٔ بازیابی با خطای `transaction_timeout` شکست خورد (بخش ۵).
- **اسکن Grype روی ایمیج‌ها:** در CI اجرا شد و شکست خورد. ایمیج‌های پایهٔ `postgres:16.16-alpine3.24`، `node:22.24.0-alpine3.25`، `certbot/certbot:v3.1.0`، `redis:7.4.12-alpine`، `alpine:3.24` و `nginx:1.31.11-alpine3.24` و ایمیج‌های ساخته‌شدهٔ `web` و `backup` آسیب‌پذیری‌های High/Critical قابل رفع دارند؛ اسکن ایمیج `api` و `python:3.12-slim` پاس شد. کارهای «Dependency audit» و «Dependency review» پاس شدند و کار «Generate SBOM» skip شد. ایمیج‌های پایه به‌روز شده‌اند (`alpine:3.24` برای backup، `node:22.24.0-alpine3.25` و `nginx:1.31.11-alpine3.24` برای web، `postgres:16.16-alpine3.24`، `redis:7.4.12-alpine` و `certbot/certbot:v3.1.0`)، اما هنوز در CI دوباره اجرا نشده‌اند.
- **Dependabot:** برای npm، pip، Docker و Docker Compose تنظیم شده است؛ اجرای واقعی به‌روزرسانی‌های آن در این محیط دیده نشد.
- **قرارداد OpenAPI:** کار CI «API contract (OpenAPI)» شکست خورد چون `openapi.json` موجود با خروجی `scripts/export_openapi.py` هم‌خوان نیست و باید بازتولید شود.
- **نصب و اجرای واقعی نصب‌کننده ویندوز روی سیستم کاربر و رابط Electron:** انجام نشد؛ نصب‌کننده هم امضای کد ندارد.
- **APK اندروید، دستگاه فیزیکی و PWA:** کارهای CI ساخت APK دیباگ و ریلیز پاس شدند، اما نصب و آزمون APK روی دستگاه واقعی و آزمون PWA انجام نشد.
- **Playwright/axe و آزمون end-to-end مرورگر:** کار CI «Accessibility (axe)» پاس شد. کار «End-to-end tests (optional)» ۲۳ تست پاس و ۳ تست شکست داشت: قانون `scrollable-region-focusable` در axe روی ناحیهٔ `div[aria-label=\"گردش حساب‌ها\"]`، سه‌گانه بودن برچسب «از تاریخ شمسی» در گزارش دستگاه ثبت‌کننده، و دیده نشدن پروندهٔ جدید در آزمون live-refresh تا ۳۵ ثانیه. این سه مورد باید رفع شوند. Playwright/axe در این محیط اجرا نشد.
