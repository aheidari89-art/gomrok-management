# راهنمای API نسخه 0.6.21

در محیط توسعه OpenAPI در `/openapi.json` و Swagger در `/docs` در دسترس است. در محیط production این دو مسیر بسته‌اند. تمام endpointهای برنامه زیر پیشوند `/api` هستند.

## احراز هویت و نشست

| روش | مسیر | توضیح |
|---|---|---|
| POST | `/api/auth/login` | نام کاربری و رمز؛ access token و refresh token صادر می‌کند |
| POST | `/api/auth/refresh` | refresh token را چرخانده و access/refresh جدید می‌دهد |
| GET | `/api/auth/me` | اطلاعات کاربر جاری |
| GET | `/api/auth/sessions` | نشست‌های جاری کاربر؛ مدیر سیستم همه نشست‌ها را می‌بیند |
| DELETE | `/api/auth/sessions/{session_id}` | لغو نشست؛ مدیر می‌تواند نشست کاربر دیگر را هم لغو کند |
| POST | `/api/auth/logout` | لغو نشست جاری |

رمز عبور Argon2 hash می‌شود. Refresh token خام در دیتابیس ذخیره نمی‌شود؛ فقط SHA-256 آن ثبت می‌شود. access token کوتاه‌عمر و وابسته به نشست revocable است. پس از ۸ تلاش ناموفق ورود، کلید ترکیبی نام کاربری/IP به مدت ۱۵ دقیقه قفل می‌شود.

## نقش‌ها

- `ADMIN`: تنظیمات، مدیریت کاربر، دسترسی مدیریتی، تأیید و ارسال حسابداری.
- `OPERATIONS_MANAGER`: عملیات، تأیید پرونده و ایجاد بسته حسابداری.
- `RECORDER`: ثبت اطلاعات پایه، پرونده، هزینه و سند در محدوده پرونده مجاز.
- `ACCOUNTING`: مشاهده پرونده‌های آماده/ارسال‌شده/بسته‌شده، ثبت و ویرایش پرونده، هزینه، واریزی، حساب بانکی و صورتحساب، دانلود بسته و تأیید دریافت؛ صدور بسته و تنظیمات دسته‌ها را ندارد.

کنترل نقش در بک‌اند اعمال می‌شود؛ مخفی بودن دکمه به‌تنهایی امنیت نیست.

## اطلاعات پایه و پرونده

| روش | مسیر | مجوز نوشتن |
|---|---|---|
| GET/POST | `/api/drivers` | POST: مدیر/مدیر عملیات/ثبت‌کننده |
| GET/POST | `/api/owners` | POST: مدیر/مدیر عملیات/ثبت‌کننده |
| GET | `/api/categories` | کاربر احراز هویت‌شده |
| POST/PATCH | `/api/categories`, `/api/categories/{id}` | مدیر سیستم |
| POST | `/api/cases` | مدیر/مدیر عملیات/ثبت‌کننده |
| GET | `/api/cases` | داده متناسب با نقش و مالکیت |
| GET/PATCH | `/api/cases/{id}` | اصلاح در محدوده دسترسی و version |
| POST | `/api/cases/{id}/status` | مدیر/مدیر عملیات |

برای راننده، صاحب بار و پرونده، کلاینت می‌تواند UUID خودش را ارسال کند تا retry آفلاین idempotent باشد. همان UUID با payload متفاوت پاسخ 409 می‌دهد.

## هزینه‌ها و مدارک

| روش | مسیر | توضیح |
|---|---|---|
| POST | `/api/expenses` | هزینه با `client_uuid` و هش payload |
| GET | `/api/cases/{id}/expenses` | ریز هزینه پرونده |
| PATCH/DELETE | `/api/expenses/{id}` | اصلاح نسخه‌دار / حذف نرم audit شده |
| POST | `/api/cases/{id}/attachments` | multipart با `file` و اختیاری `expense_id` |
| GET | `/api/attachments/{id}` | دانلود احراز هویت‌شده |

مبالغ عدد صحیح نامنفی و ریال‌اند. مبلغ ثابت غیرقابل‌ویرایش توسط سرور کنترل می‌شود. اگر همان `client_uuid` با payload متفاوت ارسال شود 409 برمی‌گردد. فایل‌های JPG/JPEG/PNG/PDF با سقف پیش‌فرض ۱۵ MiB قابل قبول‌اند. signature ابتدایی و checksum بررسی می‌شوند؛ آنتی‌ویروس نصب نشده است.

## همگام‌سازی و گزارش‌ها

- `GET /api/sync/bootstrap`: دریافت داده اولیه متناسب با نقش.
- `GET /api/dashboard`
- `GET /api/reports/expense-summary?group_by=category|owner|type|user`
- `GET /api/reports/owner-profit`: سود هر صاحب بار (جمع واریزی منهای جمع هزینه‌ها) با فیلتر اختیاری `from_date` و `to_date` روی تاریخ ورود پرونده
- `GET /api/reports/incomplete-documents`
- `GET /api/reports/cases?from_date=&to_date=&case_ids=`: فهرست پرونده‌های در دسترس نقش با ریز هزینه‌های هر پرونده. ثبت‌کننده فقط پرونده‌های خودش را می‌بیند.
- `GET /api/reports/export.pdf?from_date=&to_date=&case_ids=`: خروجی PDF استاندارد A4 شامل هر پرونده و تمام هزینه‌های آن.
- `GET /api/reports/export.xlsx?report_type=cases|expenses&from_date=&to_date=&case_ids=`: خروجی Excel. برای `cases` برگه‌های `Trucks` و `Expenses` ساخته می‌شود. `case_ids` فهرست شناسه‌های جداشده با ویرگول است و برای `cases` پرونده‌های انتخابی را محدود می‌کند (حداکثر ۵۰۰ پرونده)؛ بدون آن همه پرونده‌های بازه زمانی گرفته می‌شوند.
- `GET /api/reports/bank-accounts?from_date=&to_date=&bank_account=`: گزارش حساب‌های بانکی برای مدیر سیستم و حسابدار. خلاصه هر حساب (موجودی اولیه، واریز و برداشت بازه، مانده پایان بازه، مانده واقعی فعلی)، گردش تراکنش‌های بازه با مانده پس از هر تراکنش و جمع‌ها را برمی‌گرداند. `bank_account` عنوان حساب را محدود می‌کند و `available_accounts` همه حساب‌ها را برای فیلتر نشان می‌دهد.
- `GET /api/reports/bank-accounts/export.xlsx` و `GET /api/reports/bank-accounts/export.pdf`: خروجی Excel (برگه‌های `Accounts` و `BankLines`) و PDF استاندارد A4 گزارش بانکی با همان فیلترها. برای فیلتر حسابی که وجود ندارد خروجی PDF پاسخ 404 می‌دهد.

تاریخ‌های ورودی API ISO-8601 با timezone هستند. UI تاریخ شمسی را به تاریخ استاندارد تبدیل می‌کند.

## حسابداری

| روش | مسیر | دسترسی |
|---|---|---|
| POST | `/api/accounting/export` | مدیر/مدیر عملیات/ثبت‌کننده |
| GET | `/api/accounting/recipients` | مدیر/مدیر عملیات/ثبت‌کننده |
| GET | `/api/accounting/batches` | مدیر/مدیر عملیات/حسابداری/ثبت‌کننده |
| GET | `/api/accounting/batches/{id}` | مدیر/مدیر عملیات/حسابداری/ثبت‌کننده |
| GET | `/api/accounting/batches/{id}/download` | مدیر/مدیر عملیات/حسابداری/ثبت‌کننده |
| POST | `/api/accounting/batches/{id}/acknowledge` | مدیر/حسابداری |

ثبت‌کننده فقط پرونده‌های آماده خودش را می‌تواند بفرستد و فقط بسته‌های ارسالی خودش را می‌بیند و دریافت می‌کند.

برای ایجاد بسته، body آرایه شناسه پرونده‌ها و هدر `Idempotency-Key` اختیاری است. مقدار کلید باید ۸ تا ۱۰۰ نویسه از مجموعه حروف/عدد/نقطه/خط تیره/underscore/colon باشد. در مرورگر، هدر مذکور در CORS مجاز شده است. روی PostgreSQL، درخواست‌های هم‌زمان دارای یک کلید با advisory lock سریال می‌شوند تا درخواست دوم بسته اول را replay کند. اگر کلید تکراری برای همان مجموعه پرونده‌ها ارسال شود، همان آرشیو ذخیره‌شده برگردانده می‌شود؛ استفاده از همان کلید برای پرونده‌های دیگر پاسخ 409 دارد. هر بسته حداکثر ۲۰۰ پرونده می‌پذیرد.

تأیید دریافت بسته (`POST /api/accounting/batches/{id}/acknowledge`) بدنه `notes` و `payments` دارد. برای هر تریلی که هزینه دارد، یک مورد `{case_id, bank_account}` با عنوان حساب بانکی فعال لازم است. حساب‌های انتخاب‌شده باید مانده کافی داشته باشند؛ در غیر این صورت پاسخ 409 برمی‌گردد و هیچ تغییری ثبت نمی‌شود. با تأیید موفق، برای هر تریلی یک ردیف برداشت در صورتحساب حساب انتخاب‌شده ثبت می‌شود و حساب بانکی هزینه‌های آن پرونده به همان حساب تغییر می‌کند. تریلی بدون هزینه نیازی به انتخاب حساب ندارد و تأیید دوباره همان بسته برداشت تکراری نمی‌سازد. حساب انتخاب‌شده هر تریلی روی قلم همان بسته (`ExportBatchItem.bank_account`) ذخیره می‌شود و در پاسخ `GET /api/accounting/batches/{id}`، هر تریلی فیلد `bank_account` با همان حساب دارد.

ZIP دارای `Accounting.xlsx` با نه برگه، پوشه `Documents` و `manifest.json` است. شناسه‌ها در شیت‌ها برای حفظ رابطه‌ها باقی می‌مانند. فایل آرشیو روی volume سرور ثبت می‌شود و SHA-256 در رکورد بسته نگهداری می‌شود. API اتصال واقعی به برنامه حسابداری دیگری را ادعا نمی‌کند.

## واریزی، حساب بانکی و صورتحساب

| روش | مسیر | دسترسی |
|---|---|---|
| POST | `/api/receipts` | مدیر/مدیر عملیات/ثبت‌کننده |
| PATCH/DELETE | `/api/receipts/{receipt_id}` | سازنده یا نقش‌های مدیریتی |
| GET | `/api/cases/{case_id}/receipts` | کاربر با دسترسی به همان پرونده |
| GET | `/api/banks` | کاربر احراز هویت‌شده |
| POST/PATCH | `/api/banks`, `/api/banks/{bank_id}` | مدیر/مدیر عملیات |
| GET | `/api/bank-lines?bank_account=` | کاربر احراز هویت‌شده |
| POST/PATCH/DELETE | `/api/bank-lines`, `/api/bank-lines/{line_id}` | مدیر/مدیر عملیات |

واریزی مبلغ ریال، مبلغ دلار و نرخ ارز دارد. اگر مبلغ دلار ارسال نشود از نرخ ارز محاسبه می‌شود. `client_uuid` تکراری با payload یکسان پاسخ همان واریزی را برمی‌گرداند و با payload متفاوت پاسخ 409 می‌دهد. عنوان حساب بانکی یکتا است. هر ردیف صورتحساب باید مبلغ برداشت یا واریز مثبت داشته باشد. پاسخ `GET /api/banks` برای هر حساب `balance_rial` دارد: موجودی اولیه به‌علاوه جمع واریزها منهای جمع برداشت‌های صورتحساب (ردیف‌های حذف‌نشده).

## محدودسازی نرخ درخواست

هر نشانی IP می‌تواند در هر دقیقه تعداد محدودی درخواست به مسیرهای `/api/...` بفرستد. مقدار پیش‌فرض **۶۰۰ درخواست در دقیقه** است و با متغیر محیطی `RATE_LIMIT_PER_MINUTE` تغییر می‌کند. مقدار `0` این محدودیت را خاموش می‌کند.

در استقرار Docker، nginx برای هر درخواست `X-Real-IP` و `X-Forwarded-For` را با نشانی واقعی کلاینت بازنویسی می‌کند. API این سرآیندها را فقط از نشانی‌های فهرست `TRUSTED_PROXIES` می‌پذیرد؛ مقدار پیش‌فرض در `docker-compose.yml` برابر `172.16.0.0/12` است. پس هر کاربر سهم ۶۰۰ درخواست خودش را دارد و کلاینت نمی‌تواند با سرآیند جعلی سهم تازه بسازد. uvicorn هم همین فهرست را با پرچم `--forwarded-allow-ips` می‌گیرد تا فقط شبکهٔ داخلی بتواند نشانی کلاینت را اعلام کند.

### پرچم‌های uvicorn

هر جای پروژه پرچم‌های uvicorn عمدی و کم است:

- **Docker (تولید):** `--proxy-headers --forwarded-allow-ips=${TRUSTED_PROXIES:-172.16.0.0/12}`. فقط nginx داخل شبکهٔ داخلی می‌تواند نشانی کلاینت را اعلام کند. مقدار `*` امن نیست و استفاده نمی‌شود.
- **آزمون Playwright:** `--log-level warning`. سرور روی `127.0.0.1` است و پروکسی ندارد، پس پرچم پروکسی لازم نیست و خروجی آزمون شلوغ نمی‌شود.
- **اجرای محلی ویندوز:** اسکریپت‌های `start_dev_windows.bat` و `start_single_user_dev.bat` با `--reload` کار می‌کنند. `start_lan_server.bat` پروکسی ندارد و مقدار پیش‌فرض uvicorn (`127.0.0.1`) کافی است.
- **سرویس داخلی دسکتاپ:** `desktop_entry.py` با `proxy_headers=False` اجرا می‌شود؛ پروکسی جلوی آن نیست و برنامهٔ محلی نمی‌تواند نشانی کلاینت را جعل کند.
- **`--workers` استفاده نمی‌شود.** محدودیت نرخ در حافظهٔ همان پروسه است و کارهای پس‌زمینه (پشتیبان‌گیری خودکار و نگهداری ممیزی) یک بار اجرا می‌شوند. با چند worker سهم هر کاربر چند برابر می‌شود و کار پس‌زمینه چند بار اجرا می‌شود.

عملیات سنگین سهم جداگانه و سخت‌گیرانه‌تری دارند: `GET /api/admin/backup`، `POST /api/admin/backups/run`، `POST /api/accounting/export`، `GET /api/reports/export.xlsx`، `GET /api/reports/export.pdf`، `GET /api/reports/bank-accounts/export.xlsx`، `GET /api/reports/bank-accounts/export.pdf`، `GET /api/audit-logs/export` و `POST /api/admin/ai-diagnose`. مقدار پیش‌فرض برای هر مسیر **۱۰ درخواست در دقیقه** برای هر IP است و با `HEAVY_RATE_LIMIT_PER_MINUTE` تغییر می‌کند. مقدار `0` این محدودیت اضافی را خاموش می‌کند. این درخواست‌ها در سهم عمومی هم حساب می‌شوند.

پس از عبور از حد، پاسخ `429` با هدر `Retry-After` (ثانیه تا آزاد شدن) برگردانده می‌شود. مسیر `/ready` بیرون از `/api` است و برای probe کانتینر محدود نمی‌شود. درخواست‌های loopback (برنامهٔ دسکتاپ به سرویس داخلی خودش) محدود نمی‌شوند تا همگام‌سازی بزرگ آفلاین خودش را نبندد. محدودیت در حافظه و برای هر IP جدا نگه داشته می‌شود؛ نسخهٔ فعلی یک process اجرا می‌کند.

## حسابرسی

`GET /api/audit-logs` برای مدیر سیستم و مدیر عملیات است. فیلتر `entity_type`، `entity_id`، `action`، `from_date` و `to_date` دارد. API مسیر update/delete ندارد و Migration triggerهای دیتابیس نیز تغییر و حذف مستقیم ردیف‌های Audit را رد می‌کند.

`GET /api/audit-logs/retention` و `PUT /api/audit-logs/retention` فقط برای مدیر سیستم است. مدت نگهداری پیش‌فرض ۷۳۰ روز و بازهٔ مجاز ۳۰ تا ۳۶۵۰ روز است. `GET /api/audit-logs/export` با `format=csv|json` خروجی بازه‌دار می‌دهد و خودش با رویداد `EXPORT_AUDIT` ثبت می‌شود. سیاست کامل در `docs/audit.md` است.

## فهرست کامل مسیرها (تولیدشده از کد، نسخه 0.6.21)

| متد | مسیر |
|---|---|
| GET | `/api/health` |
| POST | `/api/auth/login` |
| POST | `/api/auth/refresh` |
| GET | `/api/auth/me` |
| GET | `/api/auth/sessions` |
| DELETE | `/api/auth/sessions/{session_id}` |
| POST | `/api/auth/logout` |
| GET | `/api/users` |
| POST | `/api/users` |
| PATCH | `/api/users/{user_id}` |
| GET | `/api/drivers` |
| POST | `/api/drivers` |
| PATCH | `/api/drivers/{driver_id}` |
| GET | `/api/owners` |
| POST | `/api/owners` |
| PATCH | `/api/owners/{owner_id}` |
| GET | `/api/categories` |
| POST | `/api/categories` |
| PATCH | `/api/categories/{category_id}` |
| POST | `/api/cases` |
| GET | `/api/cases` |
| GET | `/api/cases/{case_id}` |
| PATCH | `/api/cases/{case_id}` |
| POST | `/api/cases/{case_id}/status` |
| POST | `/api/expenses` |
| PATCH | `/api/expenses/{expense_id}` |
| DELETE | `/api/expenses/{expense_id}` |
| GET | `/api/cases/{case_id}/expenses` |
| GET | `/api/cases/{case_id}/receipts` |
| POST | `/api/receipts` |
| PATCH | `/api/receipts/{receipt_id}` |
| DELETE | `/api/receipts/{receipt_id}` |
| GET | `/api/banks` |
| POST | `/api/banks` |
| PATCH | `/api/banks/{bank_id}` |
| GET | `/api/bank-lines` |
| POST | `/api/bank-lines` |
| PATCH | `/api/bank-lines/{line_id}` |
| DELETE | `/api/bank-lines/{line_id}` |
| POST | `/api/cases/{case_id}/attachments` |
| GET | `/api/attachments/{attachment_id}` |
| GET | `/api/sync/bootstrap` |
| GET | `/api/dashboard` |
| GET | `/api/reports/expense-summary` |
| GET | `/api/reports/owner-profit` |
| GET | `/api/reports/incomplete-documents` |
| GET | `/api/reports/export.xlsx` |
| GET | `/api/reports/bank-accounts` |
| GET | `/api/reports/bank-accounts/export.xlsx` |
| GET | `/api/reports/bank-accounts/export.pdf` |
| GET | `/api/accounting/batches` |
| POST | `/api/accounting/export` |
| GET | `/api/accounting/batches/{batch_id}` |
| GET | `/api/accounting/batches/{batch_id}/download` |
| POST | `/api/accounting/batches/{batch_id}/acknowledge` |
| GET | `/api/audit-logs` |
| GET | `/api/admin/diagnostics` |
| GET | `/api/admin/service-log` |
| POST | `/api/admin/ai-settings` |
| POST | `/api/admin/ai-diagnose` |
| GET | `/` |
| GET | `/ready` |
