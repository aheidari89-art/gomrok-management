# ساختار پایگاه داده

پایگاه داده عملیاتی PostgreSQL است. SQLite صرفاً برای توسعه/تست محلی استفاده می‌شود. شناسه‌ها UUID متنی‌اند تا کلاینت آفلاین بتواند شناسه را پیش از همگام‌سازی تولید کند. همه مبالغ `BIGINT` و واحد آن‌ها ریال است.

## جداول

| جدول | کاربرد |
|---|---|
| `users` | کاربران، هش Argon2، نقش و وضعیت حساب |
| `user_sessions` | نشست دستگاه، هش refresh token، انقضا و زمان ابطال |
| `login_throttles` | شمار تلاش ورود ناموفق و قفل موقت |
| `drivers` | اطلاعات رانندگان قابل استفاده مجدد |
| `cargo_owners` | اطلاعات صاحب بار قابل استفاده مجدد |
| `truck_cases` | پرونده مستقل هر ورود؛ پلاک کشنده unique نیست؛ `version` برای optimistic concurrency |
| `expense_categories` | دسته و تعرفه هزینه؛ تغییر تعرفه روی تراکنش قدیمی اثر نمی‌گذارد |
| `expenses` | هزینه با `client_uuid` یکتا، هش payload درخواست، snapshot نام/نوع/الزام سند و مبلغ ریالی |
| `attachments` | سند ذخیره‌شده خارج از web root، checksum و ارتباط اختیاری با هزینه |
| `audit_logs` | رویدادهای مالی و تغییرات مهم با مقدار قبل/بعد |
| `export_batches` | بسته حسابداری، کلید idempotency، محل آرشیو و SHA-256 |
| `export_batch_items` | ارتباط بسته و پرونده |

## قواعد حفاظت مالی

- مبلغ ثبت‌شده در `expenses.amount_rial` از تعرفه جاری مستقل است.
- نام دسته، نوع هزینه و الزام پیوست در لحظه ثبت snapshot می‌شوند.
- `client_uuid` مانع ثبت دوباره هزینه است؛ `client_payload_hash` درخواست متفاوت با همان شناسه را رد می‌کند.
- حذف هزینه نرم است (`is_deleted=true`) و audit ثبت می‌شود.
- اصلاح پرونده/هزینه با `version` انجام می‌شود؛ نسخه قدیمی پاسخ 409 می‌گیرد.
- `audit_logs` در API endpoint ویرایش/حذف ندارد. Migration شماره 0004 triggerهای SQLite و PostgreSQL را برای رد UPDATE/DELETE ایجاد می‌کند.
- `export_batches.archive_path` و `archive_sha256` امکان دریافت مجدد همان فایل خروجی و کنترل تمامیت آن را می‌دهند.
- `user_sessions` refresh token خام نگهداری نمی‌کند؛ فقط hash token ذخیره می‌شود.

## Migrationها

1. `0001_initial`: جداول اصلی.
2. `0002_user_sessions`: نشست‌های قابل لغو.
3. `0003_export_archives`: کلید idempotency و فایل آرشیو.
4. `0004_security_audit_guards`: محدودسازی ورود و triggerهای append-only.
5. `0005_expense_idempotency_payload`: هش کامل payload هزینه.

برای ارتقا از `backend` اجرا کنید:

```bash
alembic upgrade head
```

در Docker این فرمان قبل از اجرای Uvicorn اجرا می‌شود.
