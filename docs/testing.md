# گزارش آزمون نسخه 0.6.7

تاریخ اجرا: 2026-12-11. همه داده‌های این آزمون‌ها ساختگی و مختص محیط تست بوده‌اند.

گزارش پیشین این سند برای نسخه ۰.۳.۷ و ۲۴ تست بود. در نسخهٔ ۰.۶.۶ مجموعهٔ تست‌ها به ۸۶ تست بک‌اند، ۱۸ تست فرانت‌اند (Vitest) و ۱۷ تست دسترس‌پذیری رسیده است.

## ۱. تست‌های خودکار API

فرمان اجرا:

```bash
cd backend
PYTHONPATH=. python -m pytest -q
```

نتیجه: **82 passed**.

در CI هم هر ۸۶ تست پاس می‌شوند.

پوشش آزمون:

- ورود، role protection و عدم دسترسی کاربر حسابداری به مسیرهای عملیاتی.
- تکرار پلاک کشنده در پرونده‌های مختلف و جستجوی شماره پرونده/پلاک.
- استفاده مجدد از شناسه راننده، صاحب بار و پرونده در ارسال آفلاین.
- ثبت، ویرایش و حذف نرم واریزی؛ کنترل مبلغ ریال/دلار/نرخ ارز و تعارض نسخه.
- حساب بانکی و ردیف صورتحساب؛ منع عنوان حساب تکراری و منع ردیف بدون مبلغ.
- هدرهای امنیتی API و `Cache-Control: no-store`.
- CORS preflight با هدر `Idempotency-Key` برای ارسال idempotent حسابداری.
- جلوگیری از افشای رکورد پرونده/هزینه در replay شناسه تکراری متعلق به کاربر دیگر.
- پشتیبان، خطاهای بازیابی، تشخیص سرویس، کاربر تک‌نفره و بازنشانی رمز توسط مدیر.

## ۲. مهاجرت‌ها

نتیجه: Migration تا `0010_banks_bank_lines (head)` موفق شد. جدول‌های `receipts`، `banks` و `bank_lines` و همچنین جداول نشست، محدودسازی ورود، آرشیو حسابداری و ستون هش payload هزینه کنترل شدند.

## ۳. پشتیبان

نتیجه: رمزگذاری AES/PBKDF2، رمزگشایی، بررسی HMAC و تشخیص تغییر بایت فایل با فایل ساختگی موفق بود. این تست جایگزین اجرای pg_dump یا بازیابی PostgreSQL واقعی نیست.

## ۴. فرانت‌اند

- **۵ تست Vitest** در محیط `jsdom` برای فرم ثبت و ویرایش واریزی موفق شدند.
- **Build واقعی Vite (`tsc -b && vite build`) موفق شد** و پوشهٔ `frontend/dist` ساخته شد. بررسی type-check هم بخشی از همین build است.
- فرم ثبت و ویرایش واریزی در مرورگر واقعی آزموده شد: ساخت، ویرایش و به‌روز شدن جمع واریزی‌ها.

تست‌های فرانت‌اند در `frontend/src/receipts/` هستند:

- `ReceiptForm.test.tsx`: ارسال مبلغ ریال، دلار و نرخ ارز در فرم ثبت واریزی.
- `ReceiptEditForm.test.tsx`: ارسال مبلغ ریال، حساب بانکی و توضیحات اصلاح‌شده در فرم ویرایش واریزی.

این تست‌ها ارتباط با سرور را شبیه‌سازی می‌کنند و جای آزمون کامل مرورگر یا API واقعی را نمی‌گیرند.

## ۵. آزمون‌های محیطی که در این ماشین انجام نشدند

- Docker image build و اجرای Compose.
- PostgreSQL 16 واقعی و آزمون بار/هم‌زمانی چند worker.
- نصب‌کننده ویندوز و اجرای واقعی `.bat` روی ویندوز.
- نصب PWA در Chrome Android و Edge/Chrome Windows.
- camera capture، قطع ناگهانی برق/مرورگر، پر شدن IndexedDB و همگام‌سازی end-to-end بین دو دستگاه.
- تمرین restore مخرب روی staging PostgreSQL.
- Import/preview/approval در مرورگر واقعی، انتقال Wi-Fi، APK و EXE.

## ۶. نتیجه

Backend API و قواعد مالی/مجوزها با **۸۶ تست خودکار** و Migration SQLite تا `0010_banks_bank_lines` بررسی شدند. Backup integrity، **۱۸ تست Vitest**، **۱۷ تست دسترس‌پذیری** و **build واقعی Vite** موفق بودند. PostgreSQL واقعی، Docker و نصب‌کننده/دستگاه فیزیکی هنوز آزمون نشده‌اند؛ پس این نسخه را Go-Live certified تلقی نکنید.

## ۷. آزمون‌های تکمیلی انتشار

- هدرهای امنیتی API و `Cache-Control: no-store`.
- CORS preflight با هدر `Idempotency-Key` برای ارسال idempotent حسابداری.
- جلوگیری از افشای رکورد پرونده/هزینه در replay شناسه تکراری متعلق به کاربر ثبت‌کننده دیگر.

این موارد بخشی از ۶۴ تست بک‌اند هستند.

triggerهای append-only در SQLite مهاجرت‌یافته با رکورد ساختگی آزموده شدند؛ هر دو دستور مستقیم UPDATE و DELETE با خطای دیتابیس مسدود شدند. Compose YAML با parser و اسکریپت‌های shell از نظر syntax بررسی شدند.

## ۸. بسته انتقال گوشی به رایانه

- آزمون رمزگذاری/رمزگشایی بسته با Web Crypto، AES-256-GCM و PBKDF2-SHA256 انجام شد.
- آزمون رمز اشتباه نیز انجام شد و فایل با رمز نادرست باز نشد.
- تست‌های API مربوط به اصلاح راننده و صاحب بار با audit log در همان ۸۲ تست بک‌اند پاس شدند.

## ۹. اجرای همهٔ تست‌ها با یک فرمان (نسخه 0.6.7)

اسکریپت `scripts/test_all.sh` تست‌های بک‌اند و فرانت‌اند را پشت سر هم اجرا می‌کند. اگر یک مجموعه شکست بخورد، مجموعهٔ دیگر هم اجرا می‌شود و در پایان کد خطا برمی‌گردد.

```bash
bash scripts/test_all.sh
```

روی ویندوز می‌توانید `scripts\test_all.bat` را هم اجرا کنید؛ همان اسکریپت را با Git Bash صدا می‌زند.

- **بک‌اند:** `PYTHONPATH=. python -m pytest -q` در پوشهٔ `backend`. اسکریپت نخست `$PYTHON` را می‌آزماید، بعد `.venv` پروژه را و بعد `python3`/`python` را. هر مفسری که `pytest` داشته باشد انتخاب می‌شود.
- **فرانت‌اند:** `npm test` در پوشهٔ `frontend` که `vitest run` است. پیش از آن باید یک بار `npm install` اجرا شده باشد.

نتیجهٔ اجرای آخر در این ماشین: **۸۶ تست بک‌اند + ۱۸ تست فرانت‌اند، همه پاس**. `npm run build` هم پاس شد.

### CI در گیت‌هاب

فایل `.github/workflows/ci.yml` همین دو مجموعه را روی هر `push`، هر `pull_request` و همچنین با اجرای دستی (`workflow_dispatch`) در GitHub Actions اجرا می‌کند. شاخهٔ `main` محافظت شده است و push مستقیم رد می‌شود؛ تغییرها از شاخهٔ جدا و pull request می‌گذرند و merge شدن PR یک رویداد `push` روی `main` می‌سازد که CI را دوباره اجرا می‌کند. برای اجرای دستی بدون commit، از تب Actions دکمهٔ «Run workflow» را بزنید یا این فرمان را اجرا کنید:

```bash
gh workflow run ci.yml --ref main
```

بررسی‌های الزامی روی pull request: «Backend and frontend tests» و «Android APK version check». کار «Check the docs when the version changes» هم فقط در pull request اجرا می‌شود.

- کار روی `ubuntu-latest` با Python 3.12 و Node.js 20 اجرا می‌شود.
- بک‌اند: نصب `backend/requirements-dev.txt` (شامل `requirements.txt`، `pytest` و `httpx` که `starlette.testclient` لازم دارد)، بعد `python -m pytest -q` در پوشهٔ `backend`.
- فرانت‌اند: `npm ci`، بعد `npm test` و در پایان `npm run build` در پوشهٔ `frontend`. مرحلهٔ build همان `tsc -b && vite build` است، پس خطای TypeScript و خطای بسته‌بندی Vite پیش از merge دیده می‌شود.
- کار سوم و **اختیاری** با نام «Android release APK (optional)» نسخهٔ امضاشدهٔ Release را می‌سازد و به‌عنوان artifact با نام `gomrok-android-release-apk` نگه می‌دارد. این کار فقط وقتی کلید امضا در secretهای مخزن باشد اجرا می‌شود. نام secretها: `ANDROID_KEYSTORE_BASE64`، `ANDROID_KEYSTORE_PASSWORD`، `ANDROID_KEY_ALIAS` و `ANDROID_KEY_PASSWORD`. بدون آن‌ها کار پیام می‌دهد و بدون خطا تمام می‌شود.
- کار دوم و **اختیاری** با نام «Android debug APK (optional)» فایل APK دیباگ را با JDK 17 و Gradle می‌سازد و آن را به‌عنوان artifact با نام `gomrok-android-debug-apk` نگه می‌دارد. چون `continue-on-error` دارد، شکست آن merge را نمی‌بندد، اما در پول‌ریکوئست قرمز دیده می‌شود.
- کار چهارم با نام «Android APK version check» بعد از هر دو کار Android اجرا می‌شود. فایل‌های APK دیباگ و Release را دانلود می‌کند و با `aapt dump badging` مقدار واقعی `versionName` و `versionCode` را می‌خواند و با `frontend/package.json` مقایسه می‌کند. `versionCode` باید برابر `major*10000 + minor*100 + patch` باشد.
- این کار `continue-on-error` ندارد. پس اختلاف نسخه با پیام «version drift» کار را قرمز می‌کند و کل اجرا شکست می‌خورد. اگر APK ساخته نشده باشد، کار پیام می‌دهد و بدون خطا تمام می‌شود؛ چون کارهای Android همچنان اختیاری‌اند.
- کار «Docker deployment (rate limit behind nginx)» را `scripts/check_deployment_rate_limit.sh` اجرا می‌کند. این کار اختیاری نیست. با Docker Compose همان imageهای واقعی (PostgreSQL، API و nginx) را می‌سازد و بالا می‌آورد، گواهی موقت می‌سازد، و دو کانتینر کلاینت با دو نشانی متفاوت روی شبکهٔ داخلی به nginx درخواست می‌فرستند. هر کلاینت باید سهم محدودیت نرخ خودش را داشته باشد و سرآیند جعلی `X-Forwarded-For` هم سهم تازه نسازد. سپس همهٔ سرویس‌ها و گواهی موقت پاک می‌شوند. این کار حدود ۴ دقیقه طول می‌کشد.
- مرحلهٔ «Check that the version has one source» در کار تست پیش از merge بررسی می‌کند که `frontend/package.json` و `frontend/package-lock.json` یک نسخه داشته باشند و `frontend/android/app/build.gradle` نسخه را دستی نگذارد. اگر یکی نباشد، اجرا قرمز می‌شود.

### گردش کار شاخه و pull request

شاخهٔ `main` محافظت شده است و push مستقیم با خطای `GH006: Protected branch update failed` رد می‌شود. هر تغییر باید از شاخهٔ جدا و pull request بگذرد:

1. شاخهٔ تازه بسازید: `git checkout -b feature/<نام>`.
2. تغییرها را commit کنید.
3. شاخه را push کنید: `git push -u origin <نام-شاخه>`.
4. pull request باز کنید: `gh pr create --base main --head <نام-شاخه>`.
5. منتظر بمانید تا بررسی‌های الزامی سبز شوند: «Backend and frontend tests» و «Android APK version check». در pull request بررسی «Check the docs when the version changes» هم اجرا می‌شود.
6. پس از سبز شدن، PR را merge کنید. merge یک push روی `main` می‌سازد و CI روی `main` دوباره اجرا می‌شود.

اجرای دستی روی `main` همچنان از تب Actions یا `gh workflow run ci.yml --ref main` ممکن است. کارهای Android اختیاری‌اند (`continue-on-error`)، اما «Android APK version check» اختیاری نیست و drift نسخه را قرمز می‌کند.

### بالا بردن نسخه

نسخه فقط در یک جا نوشته می‌شود: `frontend/package.json`. APK نسخه را از همان فایل می‌خواند. برای جلو رفتن نسخه از اسکریپت استفاده کنید تا `package-lock.json` هم با آن جلو برود:

```bash
bash scripts/bump_version.sh          # ۰.۶.۲ -> ۰.۶.۳
bash scripts/bump_version.sh minor    # ۰.۶.۲ -> ۰.۷.۰
bash scripts/bump_version.sh 1.0.0    # نسخهٔ دقیق
```

روی ویندوز: `scripts\bump_version.bat` با همان آرگومان‌ها. اسکریپت `versionCode` را هم چاپ می‌کند. بعد از اجرا شاخهٔ تازه بسازید، تغییرهای نسخه و مستندات را commit کنید، شاخه را push کنید و pull request باز کنید. پس از merge، `main` به‌روز می‌شود و APK را دوباره بسازید.

هنگام بالا رفتن نسخه، CHANGELOG و مستندات را هم به‌روز کنید. مرحلهٔ «Check the docs when the version changes» در pull request ها اجرا می‌شود. اگر نسخهٔ `frontend/package.json` با شاخهٔ پایه فرق کند و یکی از فایل‌های زیر نسخهٔ تازه را نداشته باشد، اجرا قرمز می‌شود:

`CHANGELOG.md`، `README.md`، `docs/testing.md`، `docs/api.md`، `docs/known_limitations.md`، `docs/user_guide.md` و `BUILD-ALL-GUIDE-FA.txt`.

این بررسی را می‌توانید محلی هم اجرا کنید:

```bash
bash scripts/check_version_docs.sh main
```
- اگر یکی شکست بخورد، آن مرحله در تب Actions قرمز می‌شود و در پول‌ریکوئست به‌صورت بررسی ناموفق نشان داده می‌شود.

## ۱۰. دسترس‌پذیری (a11y)

### چه چیزی اجرا می‌شود

- فایل `frontend/e2e/a11y.spec.ts` با Playwright و `@axe-core/playwright` مرورگر واقعی را باز می‌کند و صفحه را با axe می‌سنجد.
- قواعد سنجیده‌شده: `wcag2a`، `wcag2aa`، `wcag21a` و `wcag21aa` (WCAG 2.0 و 2.1، سطح A و AA).
- فقط خطاهای `serious` و `critical` تست را رد می‌کنند. خطاهای `minor` و `moderate` گزارش می‌شوند ولی تست را نمی‌بندند. این سیاست در تابع `expectNoSeriousViolations` است.
- در CI کار «Accessibility (axe)» این فایل را اجرا می‌کند و اختیاری نیست؛ خطای serious یا critical جلوی merge را می‌گیرد.

فرمان محلی:

```bash
cd frontend
npx playwright test e2e/a11y.spec.ts
```

Playwright خودش API و فرانت‌اند را بالا می‌آورد (فایل `frontend/playwright.config.ts` با پورت‌های 8000 و 5173 و حساب `admin` / `admin`). پیش از اولین اجرا یک بار `npx playwright install chromium` لازم است.

### صفحه‌ها و حالت‌های پوشش‌داده‌شده

- صفحهٔ ورود، هم حالت عادی و هم حالت خطای ورود ناموفق.
- داشبورد و فهرست پرونده‌های تریلی.
- صندوق حسابداری، حساب‌ها و صورتحساب، ثبت واریزی، گزارش‌ها، صف همگام‌سازی، ارسال اطلاعات روزانه و عیب‌یابی.
- تنظیمات و انواع هزینه، همراه با پنل ممیزی.
- کاربران و نشست‌ها، همراه با پیام خطای فرم ناقص، پیام خطای سرور (نام کاربری تکراری) و ویرایشگر باز‌شدهٔ بخش‌ها.
- فرم ویرایش درجای حساب بانکی و فرم ویرایش درجای دسته هزینه. این دو تست داده لازم را خودشان می‌سازند و در پایان با حذف مستقیم همان ردیف‌ها از دیتابیس تست، آن را به حالت قبل برمی‌گردانند.

### پاک‌سازی دیتابیس تست

هر درخواست این فایل شناسهٔ دستگاه `a11y-suite` را می‌فرستد (در `localStorage` با کلید `gm_device_id`). پس از پایان فایل، قلاب `afterAll` نشست‌ها و ردیف‌های ممیزی همین شناسه و رکورد ورود ناموفق را از `backend/var/e2e.db` پاک می‌کند. جدول `audit_logs` حذف را نمی‌پذیرد؛ اسکریپت محافظ آن (`trg_audit_logs_no_delete`) را فقط در همین دیتابیس تست و در همان تراکنش برمی‌دارد و دوباره می‌سازد. اگر خطایی رخ دهد، rollback محافظ را برمی‌گرداند.

این برنامه مودال ندارد. فرم‌ها یا همیشه باز هستند یا با دکمه داخل صفحه باز می‌شوند؛ تأییدها با `window.confirm` انجام می‌شوند. پس تست‌های تعاملی همین حالت‌ها را می‌سنجند.

### افزودن تست تازه

1. نام دکمهٔ منو و عنوان صفحه را در `frontend/src/App.tsx` پیدا کنید. این دو ممکن است با هم فرق داشته باشند؛ عنوان در `PageTitle` است و تست باید همان را با `exact: true` انتظار داشته باشد.
2. برای صفحهٔ ثابت از کمکی `openPage(page, 'نام دکمهٔ منو', 'عنوان صفحه')` استفاده کنید. این تابع وارد می‌شود، منو را می‌زند، عنوان را می‌بیند و بررسی axe را اجرا می‌کند.
3. برای حالت تعاملی، نخست همان کاری را که کاربر می‌کند انجام دهید (باز کردن فرم، ارسال فرم ناقص، نمایش خطا) و بعد `expectNoSeriousViolations(page)` را صدا بزنید.
4. اگر تست رد شد، پیام آن نام قاعده، سطح و selector گرهٔ خطادار را چاپ می‌کند. همان گره را در کد اصلاح کنید؛ کنترل را ضعیف نکنید و خطا را پنهان نکنید.
5. اگر صفحه دو پیام `role="status"` هم‌زمان دارد (مثلاً «ورود با موفقیت انجام شد» و پیام خطا)، locator را با متن پیام محدود کنید تا تست دو گره پیدا نکند.
6. تست را اجرا کنید و مطمئن شوید همهٔ تست‌های این فایل سبز می‌شوند، نه فقط تست تازه.

نمونهٔ اصلاح‌های انجام‌شده با همین روش: افزودن `aria-label` به انتخاب نقش در جدول کاربران (خطای `select-name` با سطح critical) و به فهرست چندگانهٔ کاربران مجاز. رنگ متن‌های کم‌کنتراست در `styles.css` هم اصلاح شد تا نسبت کنتراست به حد لازم برسد.
