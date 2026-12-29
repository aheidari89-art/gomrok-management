# راهنمای API نسخه 0.6.21

در محیط توسعه OpenAPI در `/openapi.json` و Swagger در `/docs` در دسترس است. در محیط production این مسیرها هم در FastAPI و هم در nginx با پاسخ 404 بسته می‌شوند. تمام endpointهای برنامه زیر پیشوند `/api` هستند.

همه پاسخ‌ها در production هدر `Content-Security-Policy` دارند: منابع فقط از همان مبدأ، بدون اجرای صفحه در قاب، بدون `object` و با اسکریپت فقط از خود سایت. در محیط توسعه فقط صفحه‌های Swagger/ReDoc از این سیاست مستثنا هستند تا از CDN و اسکریپت درون‌خطی خودشان استفاده کنند.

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

مبالغ عدد صحیح نامنفی و ریال‌اند. مبلغ ثابت غیرقابل‌ویرایش توسط سرور کنترل می‌شود. اگر همان `client_uuid` با payload متفاوت ارسال شود 409 برمی‌گردد. فایل‌های JPG/JPEG/PNG/PDF با سقف پیش‌فرض ۱۵ MiB قابل قبول‌اند. نوع واقعی فایل از محتوای آن بررسی می‌شود: تصویر با Pillow باز و اعتبارسنجی می‌شود، PDF با pypdf خوانده می‌شود و Excel باید بسته ZIP معتبر با ساختار workbook باشد. نام ذخیره‌شده روی سرور ساخته می‌شود و نام نمایشی و مسیر فایل پاک‌سازی می‌شوند. محدودیت حجم در خود endpoint و پیش از پردازش multipart هم اعمال می‌شود.

آپلود فایل‌های سند، صورت‌حساب بانکی و پشتیبان به‌صورت اختیاری به ClamAV (clamd) فرستاده می‌شود. برای فعال‌کردن، `CLAMAV_HOST` (و در صورت نیاز `CLAMAV_PORT`) را تنظیم کنید. بدون آن اسکن انجام نمی‌شود. وقتی تنظیم شده باشد، فایل آلوده با 422 و در دسترس نبودن clamd با 503 رد می‌شود.

## همگام‌سازی و گزارش‌ها

**همگام‌سازی افزایشی:** `GET /api/sync/bootstrap` داده متناسب با نقش کاربر را برمی‌گرداند.

- بدون `since`: پاسخ کامل اولیه است (`incremental: false`) و تا ۵۰۰ پرونده اخیر (در حالت تک‌کاربره همه پرونده‌های باز و تعداد محدودی پرونده بسته) را می‌دهد. در این حالت `deleted_case_ids` همه حذف‌های تأییدشده را دارد.
- با `?since=<server_time>`: فقط ردیف‌های تغییریافته از زمان مشخص‌شده به بعد برمی‌گردند (`incremental: true`). پرونده‌های تغییریافته همراه با فقط هزینه‌ها و پیوست‌های تغییریافته همان بازه می‌آیند؛ راننده، صاحب بار و دسته‌های تغییریافته هم جداگانه ارسال می‌شوند.
- مقدار `server_time` پاسخ را به‌عنوان نشانگر (cursor) ذخیره کنید و در درخواست بعدی در `since` بگذارید. مرز مقایسه `>=` است؛ بنابراین ردیف مرزی ممکن است دوباره بیاید و کلاینت باید درج/به‌روزرسانی را idempotent انجام دهد.
- موارد پاک‌شده با شناسه اعلام می‌شوند: `deleted_case_ids` (پرونده‌های حذف‌شده با درخواست تأییدشده)، `deleted_expense_ids`، `deleted_receipt_ids` و `deleted_category_ids` (دسته غیرفعال‌شده). در حالت افزایشی فقط حذف‌های بعد از `since` برمی‌گردند؛ درخواست‌های حذف در انتظار نیز پرونده را با `deletion_pending: true` به‌روز می‌کنند.
- پاسخ فشرده‌سازی gzip دارد وقتی کلاینت `Accept-Encoding: gzip` بفرستد (حداقل اندازه ۱۰۰۰ بایت).
- پاسخ سرآیند ضعیف `ETag: W/"..."` دارد (بر پایه محتوای پاسخ بدون `server_time`). اگر درخواست بعدی `If-None-Match` همان مقدار را داشته باشد و تغییری رخ نداده باشد، پاسخ `304 Not Modified` بدون بدنه است. سرآیندهای `Cache-Control: private, no-cache` و `Vary: Authorization, X-System` از کش مشترک جلوگیری و کش خصوصی را مجبور به اعتبارسنجی می‌کنند.
- فرانت‌اند نشانگر و ETag را به‌ازای کاربر/نشانی سرور/سامانه در حافظه محلی نگه می‌دارد، در پاسخ 304 چیزی را بازنویسی نمی‌کند و بررسی خودکار را هر ۶۰ ثانیه (به‌جای ۱۵ ثانیه) یا هنگام بازگشت پنجره حداکثر هر ۸ ثانیه انجام می‌دهد. با تغییر سامانه یا پاک‌کردن داده آفلاین، نشانگر و ETag هم پاک می‌شوند.

- `GET /api/sync/bootstrap`: دریافت داده اولیه یا افزایشی متناسب با نقش (جزئیات بالا).
- `GET /api/dashboard`
- `GET /api/reports/expense-summary?group_by=category|owner|type|user` و `GET /api/reports/expense-summary/export.pdf`: خلاصه هزینه‌ها و خروجی PDF استاندارد A4 آن با همان فیلترها.
- `GET /api/reports/owner-profit` و `GET /api/reports/owner-profit/export.pdf`: سود هر صاحب بار (جمع واریزی منهای جمع هزینه‌ها) با فیلتر اختیاری `from_date` و `to_date` روی تاریخ ورود پرونده و خروجی PDF استاندارد A4 آن.
- `GET /api/reports/incomplete-documents` و `GET /api/reports/incomplete-documents/export.pdf`: هزینه‌های فاقد سند اجباری و خروجی PDF استاندارد A4 آن.
- `GET /api/reports/cases?from_date=&to_date=&case_ids=`: فهرست پرونده‌های در دسترس نقش با ریز هزینه‌های هر پرونده. ثبت‌کننده فقط پرونده‌های خودش را می‌بیند.
- `GET /api/reports/export.pdf?from_date=&to_date=&case_ids=`: خروجی PDF استاندارد A4 شامل هر پرونده و تمام هزینه‌های آن.
- `GET /api/reports/export.xlsx?report_type=cases|expenses&from_date=&to_date=&case_ids=`: خروجی Excel. برای `cases` برگه‌های `Trucks` و `Expenses` ساخته می‌شود. `case_ids` فهرست شناسه‌های جداشده با ویرگول است و برای `cases` پرونده‌های انتخابی را محدود می‌کند (حداکثر ۵۰۰ پرونده)؛ بدون آن همه پرونده‌های بازه زمانی گرفته می‌شوند.
- `GET /api/reports/bank-accounts?from_date=&to_date=&bank_account=`: گزارش حساب‌های بانکی برای مدیر سیستم و حسابدار. خلاصه هر حساب (موجودی اولیه، واریز و برداشت بازه، مانده پایان بازه، مانده واقعی فعلی)، گردش تراکنش‌های بازه با مانده پس از هر تراکنش و جمع‌ها را برمی‌گرداند. `bank_account` عنوان حساب را محدود می‌کند و `available_accounts` همه حساب‌ها را برای فیلتر نشان می‌دهد.
- `GET /api/reports/bank-accounts/export.xlsx` و `GET /api/reports/bank-accounts/export.pdf`: خروجی Excel (برگه‌های `Accounts` و `BankLines`) و PDF استاندارد A4 گزارش بانکی با همان فیلترها. برای فیلتر حسابی که وجود ندارد خروجی PDF پاسخ 404 می‌دهد.

**بهینه‌سازی و سقف گزارش‌ها:** خلاصه گزارش‌های سنگین (داشبورد، سود صاحب بار، سود و تفکیک پرونده، مطالبات، گزارش بانکی و تطبیق بانکی) پس از اولین محاسبه در جدول `report_summaries` همان سامانه ذخیره می‌شود و همه workerها از آن استفاده می‌کنند. هر نوشتن در پایگاه داده (از هر worker) این خلاصه‌ها را پاک می‌کند تا گزارش‌ها همیشه به‌روز باشند؛ عمر پیش‌فرض خلاصه‌ها با `REPORT_SUMMARY_SECONDS` (پیش‌فرض ۶۰ ثانیه، مقدار ۰ برای خاموش کردن) تعیین می‌شود و خلاصه‌های بزرگ‌تر از `REPORT_SUMMARY_MAX_BYTES` ذخیره نمی‌شوند.

**محاسبه در پایگاه داده:** جمع‌ها و گروه‌بندی اصلی گزارش‌ها در SQL انجام می‌شود، نه با خواندن همه ردیف‌ها در پایتون:
- داشبورد کارت‌های دوره فعلی و قبلی، روند ۱۲ ماه و بدهی باز را با جمع‌های شرطی و یک عدد تجمیعی SQL می‌گیرد و ردیف‌های پرونده/هزینه/واریزی را بار نمی‌کند.
- گزارش تفکیکی تعداد پرونده و جمع هزینه/واریزی هر گروه (نوع محموله، صاحب بار، راننده یا پلاک) را با `GROUP BY` در SQL می‌گیرد؛ جست‌وجوی متنی نرمال‌شده فقط روی فهرست کوچک گروه‌ها اعمال می‌شود.
- گزارش بانکی موجودی ابتدای بازه، جمع واریز و برداشت بازه، مانده پایان بازه و مانده کل هر حساب را با یک پرس‌وجوی گروهی SQL و مانده پس از هر تراکنش را با window function در SQL حساب می‌کند؛ فقط ردیف‌های تراکنش بازه برای خروجی خوانده می‌شوند.
- خلاصه هزینه (`expense-summary`) و سود صاحب بار (`owner-profit`) هم گروه‌بندی و جمع را در SQL انجام می‌دهند.

**خروجی Excel استریمی:** همه خروجی‌های Excel گزارشی (به‌جز برگه کوچک و ثابت داشبورد که نمودار دارد) با Workbook از نوع write-only ساخته می‌شوند. هر ردیف همان لحظه با اعمال برچسب‌ها، ایمن‌سازی متن و قالب عددی در فایل موقت XML نوشته می‌شود؛ فایل `.xlsx` روی دیسک ذخیره و از همان فایل به‌صورت تکه‌تکه ارسال و پس از پایان حذف می‌شود. خروجی `cases/expenses` هم ردیف‌های دیتابیس را تکه‌تکه می‌خواند و جمع هزینه هر پرونده را در SQL می‌گیرد؛ کل workbook در حافظه ساخته نمی‌شود.

بازه تاریخ گزارش حداکثر **۳۶۶ روز** است (`REPORT_MAX_RANGE_DAYS`)؛ بازه بزرگ‌تر یا تاریخ پایان قبل از شروع با پاسخ **422** رد می‌شود. تعداد رکوردهای هر گزارش یا خروجی حداکثر **۵۰٬۰۰۰** است (`REPORT_MAX_ROWS`) و در صورت عبور، پاسخ **422** با پیام کوتاه‌کردن بازه یا فیلترها برمی‌گردد. خروجی‌های Excel، PDF، CSV و JSON از فایل موقت به‌صورت تکه‌تکه (chunked) ارسال و پس از پایان درخواست حذف می‌شوند؛ خروجی JSON داشبورد و گزارش‌ها همان ساختار قبلی را دارد.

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

## صفحه‌بندی استاندارد

لیست‌های `/api/cases`، `/api/audit-logs`، `/api/accounting/batches`، `/api/bank-lines` و `/api/accounting/export/jobs` با پارامترهای `page` (از ۱) و `page_size` (۱ تا ۲۰۰) پاسخ استاندارد `{"items": [...], "total": ..., "page": ..., "page_size": ..., "pages": ..., "has_more": ...}` می‌دهند. درخواست‌های قدیمی که فقط `limit`/`offset` می‌فرستند یا هیچ‌کدام را ندارند، برای سازگاری همان آرایه قبلی را برمی‌گردانند.

## صف خروجی‌های سنگین

خروجی سنگین بسته حسابداری می‌تواند به‌جای ساخت هم‌زمان در صف پردازش شود:

| روش | مسیر | توضیح |
|---|---|---|
| POST | `/api/accounting/export/jobs` | ثبت کار خروجی (پاسخ ۲۰۲ با وضعیت `PENDING`)؛ پشتیبانی از `Idempotency-Key` |
| GET | `/api/accounting/export/jobs` | فهرست صفحه‌بندی‌شده کارهای همین سیستم |
| GET | `/api/accounting/export/jobs/{job_id}` | وضعیت `PENDING`، `RUNNING`، `DONE` یا `FAILED` و `download_url` |
| GET | `/api/accounting/export/jobs/{job_id}/download` | دریافت ZIP پس از `DONE` |

جدول `export_jobs` در دیتابیس هر سیستم است. سرویس جداگانه `worker` در Docker (فرمان `python -m app.worker`) کار را با `FOR UPDATE SKIP LOCKED` برمی‌دارد و با قفل advisory فقط یک نمونه در کل خوشه صف را می‌گردد؛ اگر آن نمونه متوقف شود، نمونه بعدی کار را ادامه می‌دهد. در استقرار Docker، workerهای وب حلقه‌های پس‌زمینه را اجرا نمی‌کنند (`RUN_BACKGROUND_JOBS=false`)؛ در اجرای محلی/تک‌کاربره همین حلقه‌ها در خود برنامه فعال‌اند. مسیر هم‌زمان قبلی (`POST /api/accounting/export`) برای سازگاری برنامه‌های فعلی باقی مانده است.

## محدودسازی نرخ درخواست

هر نشانی IP می‌تواند در هر دقیقه تعداد محدودی درخواست به مسیرهای `/api/...` بفرستد. مقدار پیش‌فرض **۶۰۰ درخواست در دقیقه** است و با متغیر محیطی `RATE_LIMIT_PER_MINUTE` تغییر می‌کند. مقدار `0` این محدودیت را خاموش می‌کند. در استقرار Redis (`REDIS_URL`)، شمارنده‌ها با یک اسکریپت اتمیک Lua در Redis نگه داشته می‌شوند و بین همه workerها و همه سیستم‌ها مشترک‌اند؛ کلید هر سیستم از توکن امضاشده (`sys`) گرفته می‌شود تا سهم هر سیستم جدا باشد و هدر `X-System` نتواند سهم تازه بسازد. پیشوند کلیدها با `RATE_LIMIT_REDIS_PREFIX` تغییر می‌کند. اگر Redis تنظیم نشده باشد یا موقتاً در دسترس نباشد، شیر مشترک PostgreSQL (جدول `api_rate_limits`) و در نهایت حافظه همان پروسه (فقط SQLite توسعه/تک‌کاربره) استفاده می‌شود؛ در صورت خطای Redis پاسخ‌ها بسته نمی‌شوند.

در استقرار Docker، nginx برای هر درخواست `X-Real-IP` و `X-Forwarded-For` را با نشانی واقعی کلاینت بازنویسی می‌کند. API این سرآیندها را فقط از نشانی‌های فهرست `TRUSTED_PROXIES` می‌پذیرد؛ مقدار پیش‌فرض در `docker-compose.yml` برابر `172.16.0.0/12` است. پس هر کاربر سهم ۶۰۰ درخواست خودش را دارد و کلاینت نمی‌تواند با سرآیند جعلی سهم تازه بسازد. uvicorn هم همین فهرست را با پرچم `--forwarded-allow-ips` می‌گیرد تا فقط شبکهٔ داخلی بتواند نشانی کلاینت را اعلام کند.

### پرچم‌های uvicorn

هر جای پروژه پرچم‌های uvicorn عمدی و کم است:

- **Docker (تولید):** `--workers ${API_WORKERS:-4} --proxy-headers --forwarded-allow-ips=${TRUSTED_PROXIES:-172.16.0.0/12}`. فقط nginx داخل شبکهٔ داخلی می‌تواند نشانی کلاینت را اعلام کند. مقدار `*` امن نیست و استفاده نمی‌شود. اندازه استخر هر worker با `DB_POOL_SIZE` (پیش‌فرض ۱۰) و `DB_MAX_OVERFLOW` (پیش‌فرض ۲۰) تنظیم می‌شود. سرویس `worker` پشتیبان‌گیری خودکار و صف خروجی‌ها را جدا از workerهای وب اجرا می‌کند.
- **آزمون Playwright:** `--log-level warning`. سرور روی `127.0.0.1` است و پروکسی ندارد، پس پرچم پروکسی لازم نیست و خروجی آزمون شلوغ نمی‌شود.
- **اجرای محلی ویندوز:** اسکریپت‌های `start_dev_windows.bat` و `start_single_user_dev.bat` با `--reload` کار می‌کنند. `start_lan_server.bat` پروکسی ندارد و مقدار پیش‌فرض uvicorn (`127.0.0.1`) کافی است.
- **سرویس داخلی دسکتاپ:** `desktop_entry.py` با `proxy_headers=False` اجرا می‌شود؛ پروکسی جلوی آن نیست و برنامهٔ محلی نمی‌تواند نشانی کلاینت را جعل کند.
- **چند worker و کارهای پس‌زمینه:** محدودیت نرخ در Redis مشترک است و بین workerها و سیستم‌ها چند برابر نمی‌شود (در نبود Redis، PostgreSQL fallback مشترک است). راه‌اندازی اولیه، پشتیبان‌گیری خودکار و صف خروجی‌ها با قفل advisory PostgreSQL هماهنگ می‌شوند تا هر کار فقط یک بار اجرا شود؛ در SQLite توسعه/تک‌کاربره یک پروسه اجرا می‌شود.

عملیات سنگین سهم جداگانه و سخت‌گیرانه‌تری دارند: `GET /api/admin/backup`، `POST /api/admin/backups/run`، `POST /api/admin/backup/restore`، `POST /api/admin/backups/restore`، `POST /api/accounting/export`، `GET /api/reports/export.xlsx`، `GET /api/reports/export.pdf`، `GET /api/reports/bank-accounts/export.xlsx`، `GET /api/reports/bank-accounts/export.pdf`، `GET /api/audit-logs/export` و `POST /api/admin/ai-diagnose`. مقدار پیش‌فرض برای هر مسیر **۱۰ درخواست در دقیقه** برای هر IP است و با `HEAVY_RATE_LIMIT_PER_MINUTE` تغییر می‌کند. مقدار `0` این محدودیت اضافی را خاموش می‌کند. این درخواست‌ها در سهم عمومی هم حساب می‌شوند.

پس از عبور از حد، پاسخ `429` با هدر `Retry-After` (ثانیه تا آزاد شدن) برگردانده می‌شود. مسیر `/ready` بیرون از `/api` است و برای probe کانتینر محدود نمی‌شود. درخواست‌های loopback (برنامهٔ دسکتاپ به سرویس داخلی خودش) محدود نمی‌شوند تا همگام‌سازی بزرگ آفلاین خودش را نبندد. محدودیت برای هر IP و هر سیستم جدا نگه داشته می‌شود و در استقرار چند-worker در Redis (با fallback به PostgreSQL) مشترک است.

## دیده‌بان خطا و درخواست‌های کند

`GET /api/admin/errors` فهرست گروه‌بندی‌شده خطاها و رویدادهای همگام‌سازی، برنامه، سرور و درخواست‌های کند را برای مدیر سیستم برمی‌گرداند. `GET /api/admin/errors/{id}` نمونه‌های ثبت‌شده را نشان می‌دهد و `GET /api/admin/errors/export?format=csv|json` خروجی می‌دهد. هر رویداد در جدول‌های `error_groups` و `error_events` دیتابیس ذخیره می‌شود و شمارش تکرار گروه به‌صورت اتمیک به‌روز می‌شود؛ فایل `errors.jsonl` فقط وقتی دیتابیس در دسترس نباشد به‌صورت افزودنی (append-only) استفاده می‌شود.

هر درخواست `/api/...` کندتر از `SLOW_REQUEST_MS` (پیش‌فرض ۱۵۰۰ میلی‌ثانیه) با منبع `slow` در جدول `error_events` با مدت `duration_ms` ثبت می‌شود. پاسخ همه مسیرهای API سرآیند `X-Response-Time-Ms` دارد. مسیرهای پارامتردار با قالب مسیر گروه‌بندی می‌شوند تا هر شناسه گروه جدا نسازد.

`GET /api/admin/errors/slowest?limit=20&hours=24&min_duration_ms=0` (فقط مدیر سیستم) کندترین درخواست‌های ثبت‌شده را بر اساس مدت نزولی برمی‌گرداند: `items` (درخواست‌های فردی با کد پیگیری، زمان، روش، مسیر، کد وضعیت، مدت و کاربر)، `by_path` (بیشترین و میانگین مدت هر مسیر و تعداد تکرار)، `total_slow`، `threshold_ms` و `window_hours`. در صفحه «دیده‌بان خطا» همین فهرست زیر عنوان «کندترین درخواست‌ها» نمایش داده می‌شود. راهنمای تست بار و تنظیم ظرفیت در `docs/load_testing.md` است.

## بازیابی پشتیبان

`POST /api/admin/backup/restore` فقط فایل ZIP واقعی و سالم را می‌پذیرد (مسیرهای داخل ZIP بررسی می‌شوند و محدودیت حجم بازشده و تعداد اعضا اعمال می‌شود). این مسیر فایل ZIP پشتیبان را به‌صورت multipart در فیلد `file` می‌پذیرد و `POST /api/admin/backups/restore` یک فایل ذخیره‌شده در پوشهٔ پشتیبان همین سیستم را با `filename` بازیابی می‌کند. رمز فایل رمزگذاری‌شده را با `password` (یا در فرم برای مسیر اول) بفرستید. هر دو مسیر فقط برای نقش ADMIN هستند و در سهم عملیات سنگین حساب می‌شوند. مدیر سیستم اصلی همهٔ سیستم‌ها یا یک سیستم را بازیابی می‌کند؛ مدیر هر سیستم فقط پشتیبان همان سیستم را (در غیر این صورت ۴۰۳). رویداد `RESTORE_BACKUP` در audit هر دیتابیس بازیابی‌شده ثبت می‌شود. در production پشتیبان‌گیری داخل برنامه بدون رمز صریح با `BACKUP_ENCRYPTION_KEY` رمز می‌شود و اگر این کلید تنظیم نشده باشد و رمزی هم فرستاده نشود، پاسخ ۵۰۳ است. پشتیبان‌گیری خودکار و `POST /api/admin/backups/run` هم از همین کلید استفاده می‌کنند و مقدار `encrypted` در audit ثبت می‌شود. در بازیابی، اگر `password` فرستاده نشود و `BACKUP_ENCRYPTION_KEY` تنظیم شده باشد، سرور همان کلید را برای باز کردن ZIP امتحان می‌کند.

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
| GET | `/api/admin/errors/slowest` |
| GET | `/api/admin/service-log` |
| POST | `/api/admin/ai-settings` |
| POST | `/api/admin/ai-diagnose` |
| GET | `/` |
| GET | `/ready` |
