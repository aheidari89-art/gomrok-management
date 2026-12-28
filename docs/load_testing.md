# تست بار، پایش کندترین درخواست‌ها و ظرفیت سرور

این راهنما برای شبیه‌سازی چند ده کاربر همزمان روی یک دیتابیس آزمایشی با حدود
۱۰۰٬۰۰۰ پرونده است. **هرگز این تست را روی دیتابیس واقعی اجرا نکنید.** از staging
یا یک کپی جداگانه استفاده کنید.

## ۱. ساخت داده آزمایشی

ابتدا migrationها را روی دیتابیس آزمایشی اجرا کنید و یک کاربر مدیر موجود داشته
باشید (مثلاً `admin`). سپس با virtualenv بک‌اند:

```bash
# نمونه SQLite محلی
PYTHONPATH=backend backend/.venv/Scripts/python.exe scripts/load_test.py seed \
  --database-url sqlite:///./var/load_test.sqlite3 --username admin --cases 100000

# نمونه PostgreSQL staging
PYTHONPATH=backend backend/.venv/Scripts/python.exe scripts/load_test.py seed \
  --database-url postgresql://gomrok:password@localhost:5432/gomrok_load \
  --username admin --cases 100000
```

اسکریپت ردیف‌ها را دسته‌دسته (پیش‌فرض ۵۰۰۰تایی) مستقیم در جدول `truck_cases`
درج می‌کند و شماره پرونده‌ها را `LOAD-000001` تا `LOAD-100000` می‌گذارد. تاریخ
ورود پرونده‌ها در ۴۰۰ روز گذشته پخش می‌شود تا گزارش‌های بازه‌ای هم داده داشته
باشند. اجرای دوباره فقط تعداد پرونده‌های کم‌شده را اضافه می‌کند.

> برای تست بار روی Docker، `RATE_LIMIT_PER_MINUTE` را در staging موقتاً بالا
> بگذارید (مثلاً `100000`) یا مستقیم به API روی loopback درخواست بدهید. همه
> کاربران شبیه‌سازی‌شده از یک IP می‌آیند و محدودیت پیش‌فرض ۶۰۰ درخواست در دقیقه
> برای هر IP پاسخ 429 می‌دهد.

## ۲. اجرای بار همزمان

API را روی staging بالا بیاورید (در اجرای محلی: `http://127.0.0.1:8000`). سپس:

```bash
PYTHONPATH=backend backend/.venv/Scripts/python.exe scripts/load_test.py run \
  --base-url http://127.0.0.1:8000 --users 40 --requests-per-user 50 \
  --username admin --password admin --json-output var/load_result.json
```

پیش‌فرض‌ها ۴۰ کاربر همزمان و ۵۰ درخواست برای هر کاربر (۲۰۰۰ درخواست) هستند.
هر کاربر جداگانه وارد می‌شود، ولی ورودها با حداکثر ۴ ورود همزمان انجام می‌شود
(`--login-concurrency`) تا هش Argon2 و استخر اتصال در فاز ورود اشباع نشوند؛
سپس با یک مانع (barrier) همه با هم‌زمان فاز درخواست‌ها را شروع می‌کنند و
ترکیبی از این درخواست‌ها را می‌فرستند:

- `GET /api/health` و `/api/dashboard`
- صفحه‌بندی و جست‌وجوی `/api/cases?page=...&page_size=50`
- جزئیات یک پرونده
- داشبورد گزارش‌ها، سود صاحب بار ۳۰ روز اخیر و خلاصه هزینه‌ها

خروجی شامل نرخ درخواست در ثانیه، توزیع کدهای وضعیت، میانه و صدک‌های ۹۵ و ۹۹
تأخیر، آمار هر سناریو، ۱۰ درخواست کند از دید کلاینت و ۱۰ درخواست کند ثبت‌شده
در دیده‌بان سرور است. با `--json-output` نتیجه کامل در یک فایل JSON ذخیره
می‌شود. اگر خطای شبکه یا پاسخ 5xx رخ دهد، کد خروج غیرصفر است.

> اجرای کامل پیش‌فرض (۴۰ کاربر × ۵۰ درخواست) برای staging با PostgreSQL است.
> SQLite فقط یک نویسنده همزمان دارد؛ ثبت رویدادهای کند و گزارش‌ها روی آن
> سریال می‌شوند. برای آزمون محلی SQLite با ۴۰ کاربر، تعداد درخواست هر کاربر را
> کم کنید (مثلاً `--requests-per-user 1 --timeout 60`) یا کاربران را به ۱۰ تا ۲۰
> کاهش دهید.

## ۳. ثبت کندترین درخواست‌ها در دیده‌بان

میان‌افزار `slow_request_monitor` در `backend/app/main.py` هر درخواست `/api/...`
را که از `SLOW_REQUEST_MS` (پیش‌فرض ۱۵۰۰ میلی‌ثانیه) کندتر باشد در جدول
`error_events` با منبع `slow` ثبت می‌کند. مسیرهای پارامتردار با قالب مسیر
گروه‌بندی می‌شوند؛ مثلاً `/api/cases/{case_id}` به‌جای یک گروه برای هر شناسه.

- پاسخ همه مسیرهای `/api/...` سرآیند `X-Response-Time-Ms` دارد.
- `GET /api/admin/errors/slowest?limit=20&hours=24&min_duration_ms=0` (فقط مدیر
  سیستم) کندترین درخواست‌ها را بر اساس `duration_ms` نزولی برمی‌گرداند؛ همراه
  با جمع هر مسیر (`by_path`) و تعداد کل درخواست‌های کند (`total_slow`).
- صفحه «دیده‌بان خطا» در برنامه همین جدول را با عنوان «کندترین درخواست‌ها»
  نشان می‌دهد.
- برای دیدن درخواست‌های کند در تست بار، مقدار `SLOW_REQUEST_MS` را در staging
  مثلاً روی ۳۰۰ یا ۵۰۰ بگذارید.

پارامترها: `limit` (۱ تا ۱۰۰)، `hours` (۱ تا ۷۲۰ ساعت، پیش‌فرض ۲۴) و
`min_duration_ms` (اختیاری). خروجی شامل `threshold_ms`، `window_hours`،
`items` و `by_path` است.

## ۴. تنظیم ظرفیت سرور

مقادیر پیش‌فرض `deployment/docker-compose.yml` برای چند ده کاربر تنظیم شده‌اند
و همه از `.env` قابل تغییرند:

| متغیر | پیش‌فرض | نقش |
|---|---|---|
| `API_WORKERS` | ۴ | تعداد workerهای uvicorn |
| `DB_POOL_SIZE` | ۱۰ | اتصال پایه هر worker به PostgreSQL |
| `DB_MAX_OVERFLOW` | ۲۰ | اتصال اضافی هر worker در اوج بار |
| `DB_POOL_TIMEOUT` | ۳۰ | ثانیه انتظار برای گرفتن اتصال از استخر |
| `DB_POOL_RECYCLE` | ۱۸۰۰ | ثانیه عمر اتصال پیش از بازسازی |
| `POSTGRES_MAX_CONNECTIONS` | ۳۰۰ | سقف اتصال‌های PostgreSQL |
| `POSTGRES_SHARED_BUFFERS` | ۲۵۶MB | حافظه اشتراکی PostgreSQL |
| `POSTGRES_EFFECTIVE_CACHE_SIZE` | ۷۶۸MB | تخمین حافظه کش سیستم‌عامل |
| `POSTGRES_WORK_MEM` | ۸MB | حافظه هر عمل مرتب‌سازی/هش |
| `POSTGRES_MAINTENANCE_WORK_MEM` | ۶۴MB | حافظه عملیات نگهداری |
| `UVICORN_LIMIT_CONCURRENCY` | ۲۵۶ | سقف همزمانی هر worker وب |
| `UVICORN_BACKLOG` | ۵۱۲ | صف اتصال‌های ورودی هر worker |
| `UVICORN_TIMEOUT_KEEP_ALIVE` | ۳۰ | ثانیه نگه‌داشتن اتصال بی‌کار |
| `SLOW_REQUEST_MS` | ۱۵۰۰ | آستانه ثبت درخواست کند |
| `REDIS_URL` | `redis://redis:6379/0` (در Docker) | مخزن مشترک محدودیت نرخ بین workerها و سیستم‌ها |
| `RATE_LIMIT_REDIS_PREFIX` | `gomrok:rate_limit` | پیشوند کلیدهای محدودیت نرخ در Redis |
| `REDIS_MAXMEMORY` | `128mb` | سقف حافظه سرویس Redis (سیاست `volatile-lru`) |

قاعده اتصال‌ها را رعایت کنید تا اتصال‌ها تمام نشوند:

```
API_WORKERS × (DB_POOL_SIZE + DB_MAX_OVERFLOW) + (DB_POOL_SIZE + DB_MAX_OVERFLOW) + حدود ۲۰ < POSTGRES_MAX_CONNECTIONS
```

با پیش‌فرض‌ها: `4 × 30 + 30 + 20 = 170 < 300`. اگر `API_WORKERS` را زیاد کردید،
یا `POSTGRES_MAX_CONNECTIONS` را بالا ببرید یا اندازه استخر هر worker را کم کنید.
`DB_POOL_SIZE` و `DB_MAX_OVERFLOW` را بیش از نیاز واقعی بزرگ نکنید؛ PostgreSQL
برای هر اتصال حافظه مصرف می‌کند. `UVICORN_LIMIT_CONCURRENCY` را هم متناسب با
استخر همان worker نگه دارید تا درخواست‌ها در صف اتصال معطل نمانند.

محدودیت نرخ در سرویس `redis` (تصویر `redis:7.4.12-alpine`، فقط در شبکهٔ داخلی) نگه
داشته می‌شود تا هر چهار worker وب (یا تعداد بیشتر) و همهٔ سیستم‌ها یک شمارنده
مشترک داشته باشند. سرویس `api` تا سالم شدن Redis صبر می‌کند و `/ready` اتصال Redis
را هم بررسی می‌کند. اگر Redis در دسترس نباشد، محدودیت نرخ روی جدول مشترک
PostgreSQL ادامه پیدا می‌کند. با شبیه‌سازی همزمان چند worker، سهم هر IP و هر سیستم
باید ثابت بماند و با تعداد workerها چند برابر نشود.

Nginx در `deployment/nginx/nginx.conf` با `worker_processes auto` و
`worker_connections 4096` و keepalive 65 ثانیه تنظیم شده است. کانفیگ سایت در
`deployment/nginx/default.conf` اتصال keepalive به upstream (۳۲)، timeout
خواندن ۱۲۰ ثانیه و buffering را دارد.

پس از تغییر `.env`:

```bash
docker compose --env-file .env -f deployment/docker-compose.yml up -d --force-recreate api web db worker
docker compose --env-file .env -f deployment/docker-compose.yml exec db \
  psql -U gomrok -d gomrok -c "SHOW max_connections;"
```

پس از تست بار، مقدار `SLOW_REQUEST_MS` و `RATE_LIMIT_PER_MINUTE` را به مقادیر
تولید برگردانید و دیتابیس آزمایشی را حذف کنید.

## ۵. ایندکس‌ها و بررسی کوئری‌های کند با EXPLAIN ANALYZE

مهاجرت `0025_query_indexes` ایندکس‌های زیر را می‌سازد (روی دیتابیس‌های قدیمی‌تر،
`apply_development_guards` همین ایندکس‌ها را برای SQLite دسکتاپ هم اضافه می‌کند):

- `ix_expenses_case_active_date` روی `expenses (truck_case_id, is_deleted, occurred_at)`
  (جایگزین ایندکس دوستونی قبلی `ix_expenses_case_date`)
- `ix_receipts_case_active_date` روی `receipts (truck_case_id, is_deleted, occurred_at)`
  (جایگزین `ix_receipts_case_date`)
- `ix_cases_created_entry` روی `truck_cases (created_by, entry_at)` برای فهرست و
  گزارش‌های محدود به پرونده‌های ثبت‌کننده
- `ix_bank_lines_account_date` روی `bank_lines (bank_account, occurred_at)` که از قبل
  وجود داشت و برای گزارش بانکی حفظ شده است
- `ix_cases_updated_at`، `ix_expenses_updated_at`، `ix_receipts_updated_at` و
  `ix_attachments_uploaded_at` برای جست‌وجوی تغییرات همگام‌سازی افزایشی (`since`)
- `ix_expenses_deleted_updated` و `ix_receipts_deleted_updated` روی
  `(is_deleted, updated_at)` برای فهرست شناسه‌های حذف‌شده در همگام‌سازی افزایشی

برای دیدن برنامه اجرای واقعی کوئری‌های داغ روی یک کپی staging/تولید (فقط SELECT):

```bash
# PostgreSQL: EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
PYTHONPATH=backend backend/.venv/Scripts/python.exe scripts/explain_queries.py \
  --database-url postgresql://gomrok:password@localhost:5432/gomrok

# SQLite: EXPLAIN QUERY PLAN + زمان اجرا
PYTHONPATH=backend backend/.venv/Scripts/python.exe scripts/explain_queries.py \
  --database-url sqlite:///./var/gomrok.sqlite3
```

اسکریپت کوئری‌های هزینه‌های فعال یک پرونده، جمع واریزی‌ها، خطوط بانک در بازه،
خلاصه حساب بانکی، فهرست پرونده‌های ثبت‌کننده و تغییرات همگام‌سازی افزایشی را
بررسی می‌کند. در PostgreSQL باید در برنامه اجرا عبارت‌هایی مثل
`Index Scan using ix_expenses_case_active_date`،
`Index Scan using ix_receipts_case_active_date`،
`Index Scan using ix_cases_created_entry` و
`Index Scan using ix_bank_lines_account_date` دیده شود و `Seq Scan` روی جدول‌های
بزرگ برای این کوئری‌ها وجود نداشته باشد. اگر `Seq Scan` دیدید، آمار PostgreSQL را
با `ANALYZE` به‌روز کنید و خروجی `EXPLAIN (ANALYZE, BUFFERS)` را بررسی کنید.

چند‌کاربره واقعی باید روی PostgreSQL اجرا شود. `make_engine` در
`backend/app/db/session.py` برای PostgreSQL از استخر اتصال (`pool_pre_ping`،
`DB_POOL_SIZE`، `DB_MAX_OVERFLOW`، `DB_POOL_TIMEOUT` و `DB_POOL_RECYCLE`) استفاده
می‌کند و هر worker وب، سرویس worker و دیتابیس هر سیستم همین تنظیمات را دارد.
تست `backend/tests/test_query_indexes.py` این تنظیمات استخر، ایندکس‌های مدل،
مهاجرت و برنامه اجرای SQLite را بررسی می‌کند.

## ۶. فشرده‌سازی، کش استاتیک، تقسیم کد فرانت و جدول‌های مجازی

- بک‌اند برای پاسخ‌های API بزرگ‌تر از ۱۰۰۰ بایت `GZipMiddleware` دارد؛ تست
  `backend/tests/test_performance.py::test_api_responses_are_gzipped` این رفتار را
  بررسی می‌کند.
- Nginx در `deployment/nginx/default.conf` فشرده‌سازی gzip (سطح ۵، حداقل ۱۰۲۴ بایت،
  شامل پاسخ‌های پروکسی‌شده) و HTTP/2، keepalive مرورگر (۶۵ ثانیه) و keepalive اتصال
  به upstream (۳۲) را دارد. فایل‌های `/assets/` با نام هش‌دار Vite یک سال کش
  می‌شوند؛ `deployment/nginx/assets-headers.conf` هدرهای امنیتی را برای این مسیر
  تکرار و `Cache-Control: public, max-age=31536000, immutable` را اضافه می‌کند
  (این فایل در `deployment/Dockerfile.frontend` کپی می‌شود).
- صفحه‌های فرانت (گزارش‌ها، صندوق حسابداری، انتقال، دریافت گوشی، عیب‌یابی، جست‌وجوی
  سراسری، مدیریت خطا، سیستم‌ها، برچسب‌ها و بخش‌های مدیریتی) با `React.lazy` و
  `Suspense` در بسته‌های جدا بارگذاری می‌شوند. Sentry فقط در صورت تنظیم
  `VITE_SENTRY_DSN` و بستهٔ دستگاه فقط هنگام ارسال بارگذاری می‌شود.
- جدول‌های طولانی پرونده‌ها و گزارش‌ها با کامپوننت `VirtualTable`
  (`frontend/src/components/VirtualTable.tsx`) مجازی می‌شوند: فقط ردیف‌های قابل مشاهده
  به‌همراه چند ردیف اضافه در DOM هستند و ردیف‌های بالا/پایین با spacer و ارتفاع ثابت
  نگه داشته می‌شوند. جدول‌های کوتاه (کمتر از ۶۰ ردیف) مانند قبل کامل رندر می‌شوند.
