## 0.6.21
- Report PDFs now correctly join and reorder Persian letters; before, text shaping failed silently and Persian text was drawn unshaped. Plates, case numbers, declaration numbers, references and account numbers stay left to right in every report PDF.
- The expense summary, owner profit and expenses without required attachment reports now have standard A4 PDF output with a button in the reports page.
- The printed documents (case summary, bank report, batch summary) share one Persian A4 layout with the embedded Vazirmatn font, header and page numbers.
- PostgreSQL migration fix: migration 0013 now uses `TIMESTAMP WITH TIME ZONE` instead of SQLite-only `DATETIME` when adding columns to `export_batches`, and migration 0014 adds `truck_cases.sent_to_pc` as `BOOLEAN NOT NULL DEFAULT FALSE`. Verified with Alembic 0011 to 0018 on a real temporary PostgreSQL 16.2 server.
- Bank accounts and receivables aging PDF exports are much faster on large data: Persian text shaping and widths are cached, ASCII values skip reshaping, short table cells draw directly, and the report canvas skips redundant bidi work. On the 2,000-case SQLite baseline, the bank accounts PDF went from over 20 seconds (over 120 seconds in a separate run) to about 8.7 seconds, and the receivables aging PDF from over 20 seconds to about 4.0 seconds.
- Oxin reports and tools now live in Gomrok: receivables aging with case and cargo-owner follow-up, case profit, the dashboard with period comparison and 12-month trend, bank statement import (Excel, CSV and PDF), bank reconciliation, data health checks, global search with saved filters, and the case breakdown by cargo type, owner, driver and plate. Every report has Excel and PDF output.
- The case breakdown controls use two tidy rows: filters first, then the calculate, Excel and PDF buttons.
- Transfer to PC and accounting batches gained bank account selection; acknowledging a batch creates the bank payment line with local wall time, so reports and date filters keep the right day and time on SQLite.
- Production hardening: `/docs`, `/redoc` and `/openapi.json` are closed, placeholder JWT secrets such as `CHANGE_ME` are rejected, `start_windows.bat` catches `CHANGE_ME` values, and nginx keeps its security headers on the app shell.
- The Windows backend bundle includes `pypdf` for PDF bank statement import.
- Version 0.6.21.

## 0.6.20
- The Windows desktop app now runs the multi-user layout by default, like the phone app: users and sessions, sync queue, daily transfer and phone imports are available. It connects to the central server (`http://localhost:8000/api` by default, the address can be changed and is remembered on the login screen) and has no local service or database, so it shares data and users with the phone. `GOMROK_EDITION=single` still starts the single-user edition with its own built-in service and database.
- Document file names in the printed case summary and in the case documents list keep their direction, so the file extension stays at the end of the name.
- Long unbroken values in the printed case fields wrap inside their column.
- Version 0.6.20.

## 0.6.19
- Tables on the dashboard, cases list, bank statement and audit log fit the minimum window width without clipped columns. The bank account form and the bank statement table now use the full width, and edit/delete buttons in tables have a gap.
- The plate type radio buttons in the case form show at normal size.
- Negative balances in the case list, dashboard and printed case summary keep the minus sign next to the digits.
- Page counters use Persian digits like the rest of the app.
- Version 0.6.19.

## 0.6.18
- Every Jalali date field now has a calendar button that opens a Persian month calendar. You can move between months and years, pick a day, or press «امروز». Typing the date by hand still works. The calendar is on the case, expense, receipt, bank account, bank statement and report filter date fields.
- Version 0.6.18.

## 0.6.17
- The owner profit report labels its total as «جمع سود», shows the minus sign next to negative amounts and wraps long owner names so all five columns fit the minimum window width.
- Version 0.6.17.

## 0.6.16
- The printed case summary keeps dates, types and amounts on one line in the expense table, prints the plate in the right order, repeats the table header on each page and keeps table rows, totals and signatures together.
- Version 0.6.16.

## 0.6.15
- The dashboard shows a "هشدار پرونده‌های معطل" panel when a case stays open, in progress or ready for accounting for 7 days or more from its entry date. The panel lists the case number, plate, driver, cargo owner, entry date, status and waiting time in days, sorted by the longest wait. It is hidden when there is no stalled case.
- Version 0.6.15.

## 0.6.14
- The reports page has a new "سود صاحب بار" table. For each cargo owner it shows the number of cases, total expenses, total receipts and profit (receipts minus expenses), sorted from the highest profit. A negative profit is shown in red. The date filters apply to the case entry date.
- New API route `GET /api/reports/owner-profit` with optional `from_date` and `to_date`.
- Version 0.6.14.

## 0.6.13
- Each case now shows its remaining balance (expenses minus receipts) in the case list and on the dashboard. The dashboard has a new "پرونده‌های بدهکار" panel that lists the cases with an unpaid balance, the count and the total debt. After a receipt is added, edited or deleted, the balance refreshes.
- Case details has a "چاپ خلاصه پرونده" button. It opens the Windows print dialog with a one-page A4 sheet: case fields, expense rows, totals, receipts, balance and the list of documents.
- Version 0.6.13.

## 0.6.12
- The app has an Apple-like look: a frosted light sidebar and top bar, a silver background, blue accent colour, capsule primary buttons, rounded inputs, pill status badges and soft rounded cards. Only `frontend/src/styles.css` changed; the logic and layout are the same on Windows, web and Android. On the Windows desktop build the scrollbars are thin and rounded too.
- Version 0.6.12.

## 0.6.11
- After a silent update the app shows a short window "به‌روزرسانی نصب شد" with "برنامه به نسخهٔ X به‌روزرسانی شد." before the update starts it writes the target version to `update-installed.json` in the user data folder, compares it with the running version on the next start, and deletes the file. A failed install leaves an older version in the file, so no wrong message appears.
- The update error detail now also covers a failed download: a 404 on the installer says "فایل نصب به‌روزرسانی روی سرور پیدا نشد (خطای ۴۰۴)." and a 5xx answer says "سرور به‌روزرسانی پاسخ درست نداد." Before, a download failure fell back to "علت دقیق در گزارش برنامه ثبت شد." because electron-updater words it as `Cannot download "...exe", status 404`.
- Version 0.6.11.

## 0.6.10
- The update error window names the step that failed: check, download or install. The detail is one short Persian line (a 404, a broken list, a bad signature, no connection, and so on) instead of the English stack trace and the "authentication token" hint; the full error goes to the console only.
- Without internet the update check no longer opens the "update did not finish" window. The `error` event of electron-updater fires before the `checkForUpdates` promise rejects, so the network check now runs there too and only writes to the console.
- The update installs without the installer pages. `quitAndInstall(true, true)` runs the NSIS installer with `/S` and opens the app again afterwards, so the user only sees the app come back. The "update is ready" window says so.
- Real Windows signing is prepared. `win.signAndEditExecutable: false` is gone, so electron-builder can sign and edit the executable again. `frontend/electron-builder.azure.cjs` adds `publisherName` and `win.azureSignOptions` (with an RFC 3161 timestamp) and reads the certificate details from environment variables. `scripts/build_windows.bat` uses it only when `GOMROK_PUBLISHER_NAME` is set, and the Release workflow passes the `GOMROK_*` and `AZURE_*` secrets to it and checks the signature when they are present.
- The `test_signing` input of the Release workflow now works. The certificate comes from openssl (New-SelfSignedCertificate hung on the build server), the passphrase is passed on the command line (an env-var passphrase made openssl wait at a prompt), and CI does not write the root store. The check step accepts a valid signature or one that only lacks a trusted root, and also fails when `app-update.yml` has no `publisherName`.
- Version 0.6.10. The desktop app installs updates without the installer pages and stays quiet when it has no internet.

## 0.6.9
- Version 0.6.9. The Windows app now shows a window when an update check, download or install fails (merged in #87), and the offline sign-in lock survives a restart (#85).
## 0.6.8
- `scripts/sign_windows_test_cert.ps1` makes a self-signed code-signing certificate with openssl for internal test builds (`New-SelfSignedCertificate` hung on the build server) of the Windows installer, writes `CSC_LINK` and `CSC_KEY_PASSWORD` for `GITHUB_ENV`, and with `-Trust` puts the certificate in the current user's Trusted Root. It writes the root certificate into the store with the store API, because `Import-Certificate` asks for a window that a build server never shows. (Windows does not let a script delete a root certificate; use `certmgr.msc` for that.) The Release workflow has a `test_signing` input that uses it for the Windows build and fails when the installer signature is not `Valid`. A manual run publishes nothing.
- When a desktop update cannot be checked, downloaded or started, the user now sees a window "به‌روزرسانی انجام نشد" with the reason and "باشه", instead of a console line only. One such window per run. A check that fails for lack of internet stays quiet, because the app works offline.
- Release workflow: the Windows job now uploads `latest.yml` and the `.blockmap` next to the installer, and fails when `latest.yml` is missing or names a file that is not on the release. The job also no longer ignores its own failure. Before, only the `Setup.exe` reached the release, so the desktop app could not find any update.
- Desktop auto-update no longer turns off the signature check (`verifyUpdateCodeSignature`). The check runs when the installer is signed and `app-update.yml` has a publisher name; the SHA-512 from `latest.yml` is always checked.
- The offline sign-in counter and its lock now live in `localStorage` (`gm_offline_lock`). Before, they were only in memory, so closing and reopening the app cleared the lock. A successful online or offline sign-in resets the counter.
- In offline sign-in, the fifth wrong password now shows the lock message "تلاش‌های ناموفق زیاد بود…" at once. Before, the lock message came only on the next attempt.
- The start screen on the phone now says "در حال بررسی اتصال به سرور…" while the app waits for the server's answer. Before, it said "در حال آماده‌سازی پایگاه داده اختصاصی…", which belongs to the single-user Windows edition. That text still shows in the single-user edition.
- The login screen now opens when the server is off. Before, the app stayed on "preparing" because the `/mode` request had no deadline and `/auth/login` waited minutes before it failed, so offline sign-in never started on the phone. Both requests now stop after 6 and 10 seconds, and the phone falls back to the saved offline sign-in.
- The phone layout now fits every screen size, in portrait and in landscape. Below 940 px the side menu becomes a narrow icon rail, safe-area padding keeps content away from notches and rounded edges, the page height uses `100dvh`, headings and plate boxes wrap instead of overflowing, and short screens get compact spacing.
- The phone side menu shows an icon and a small label for every section: dashboard, cases, new trailer, expense, receipt, accounts, accounting, send, receive, sync queue, reports, settings, users, account and diagnostics.
- Offline detection now asks the server with a real request (`/mode`, 4 second timeout) every 20 seconds, when the app comes back to the screen, and on the browser network events. `navigator.onLine` stays true in the Android WebView even with no network, so the queue was never sent by itself; now it is.
- A failed read of server data after a successful queue upload no longer shows "همگام‌سازی انجام نشد". The app now says that reading from the server failed and that the uploaded operations are already on the server.
- Fingerprint sign-in on Android. Turn it on in "حساب من"; after that the login screen offers "ورود با اثر انگشت". Logging out turns it off again. Without internet the fingerprint opens the login with the data saved on that phone. A small built-in Android plugin (`DeviceBiometricPlugin`, system prompt, API 28+) does the check, so the app needs no extra library.
- The saved token is now encrypted with an AES key that lives in the Android Keystore, and the key accepts a strong fingerprint only. A fingerprint opens a 30 second window; after that the key asks for the fingerprint again. The token is therefore readable only after the phone confirms the owner. The window exists because the key needs a fingerprint for encryption too, and the server sends a fresh token right after a fingerprint sign-in; without the window the user would have to touch the sensor twice and a cancel would break the next sign-in. Browser storage keeps the username and the profile only, and the old plain-text record is removed on start.
- Fingerprint sign-in works on Android 9 and Android 10. Android 9 has no `BiometricManager` and Android 10 has no `Authenticators` class, so the availability check calls the fingerprint hardware on 9, `canAuthenticate()` on 10, and the strong-biometric check on 11 and newer. The Keystore key also accepts a strong fingerprint only on 9 and 10, with the same 30 second window.
- Turning fingerprint sign-in on now asks for a fingerprint, as "حساب من" already said. A cancel leaves the option off.
- `docs/device-package-review.md` now describes the phone layout, the menu labels and the new offline detection.
- The API version now matches the app version: `backend/app/core/config.py` and `openapi.json` say 0.6.8.
- `docs/installation.md` now has a section on connecting the phone over Wi-Fi: the Windows firewall rule for port 8000, the LAN address in the APK build, and the `allowMixedContent` check. `README.md` points to it.
- `scripts/build_android_release.sh` now finds `apksigner` and then copies the APK to `dist`. It used to stop right after "Verify and copy the APK" with no message and no file, because `ls` failed on the missing `apksigner` name. It also stops when `capacitor.config.json` blocks HTTP, and when the signature cannot be verified.
- `scripts/build_android_debug.bat` now calls Gradle by its full path. Before, some shells said "'gradlew.bat' is not recognized". The script also stops when `capacitor.config.json` blocks HTTP, because that APK shows "server not reachable" on the phone.
- The Docker deployment check publishes nginx on a free port of `127.0.0.1` instead of fixed 80 and 443, so a program that uses those ports no longer fails the check. On failure it shows a `FAIL:` line with the reason, and the pull request comment repeats it.

## 0.6.7
- The Android build now sends the offline queue to the server directly. After sign-in, a new case, expense or document syncs as soon as the server is reachable, and the "همگام‌سازی" button in the top bar is no longer hidden. The sync queue page on the phone now works instead of doing nothing.
- When the server cannot be reached the operation still stays on the phone, and the daily transfer package still sends it to the computer.
- `docs/device-package-review.md` now says the phone syncs directly while it has a connection.

## 0.6.6
- New CI job runs the real Docker deployment (PostgreSQL, API, nginx) and checks that two clients with different `X-Forwarded-For` values keep separate rate-limit buckets, and that a forged header does not open a fresh bucket.

## 0.6.5
- Accessibility checks for the inline edit forms on the bank accounts page and the settings page. Each test creates its own row, opens the form, runs axe, and deletes the row afterwards, so the shared test database does not change.
- The category subtitle and the field hint text are darker. The axe check found their contrast too low.
- Test-only cleanup: the proxy test no longer carries dead code, and the accessibility tests share one form helper.

## 0.6.4
- Accessibility checks now cover every screen: bank accounts and statements, receipt entry, users and sessions, reports, sync queue, daily transfer, diagnostics, settings and the audit panel. They also check interactive states: a failed sign-in, an empty password reset, a duplicate-username server error and an opened inline editor.
- Fixed the missing accessible name on the role picker in the users table and on the allowed-users list in module settings.
- New Vitest test for the audit panel: after a CSV or JSON export the `EXPORT_AUDIT` row appears in the table without a manual reload.
- New backend test starts a real uvicorn server with proxy headers and proves that two clients behind the proxy keep separate rate-limit buckets, and that a forged left entry in `X-Forwarded-For` cannot create a fresh bucket.
- The API container now passes `--forwarded-allow-ips` with the `TRUSTED_PROXIES` value instead of `*`, so only the internal network can name the client address.
- `docs/testing.md` explains which accessibility rules run, which level blocks a merge, and how to add a new test.

## 0.6.3
- Audit panel in the admin area: set the retention window (30 to 3650 days, default 730), see how many records are older than it, and download CSV or JSON. Each download is itself recorded as `EXPORT_AUDIT`. Nothing is deleted automatically because the audit log is append-only.
- Request limiting per client IP (600 per minute by default, `RATE_LIMIT_PER_MINUTE`), with `Retry-After` on 429. Loopback calls from the desktop app are exempt, and offline sync stops safely on 429. Behind nginx the API uses the real client address, not the proxy address, from a `TRUSTED_PROXIES` list.
- A stricter separate limit for expensive routes (backup, accounting, report and audit exports, AI diagnosis): 10 per minute per IP per route (`HEAVY_RATE_LIMIT_PER_MINUTE`).
- Readiness at `/ready` now checks the database and write access to documents and exports, and a scheduled workflow opens an issue when the site is not ready.
- Docker: API, web and backup images are built and published to GHCR; pull requests build the images without pushing. The PostgreSQL backup and restore drill runs in CI.
- Security and delivery: optional Sentry monitoring, AES-256 encrypted backup ZIP, Dependabot, SBOM generation, OpenAPI contract check, Electron auto-update, Android update prompt, and release notes generated from pull requests.
- Accessibility checks with axe cover sign-in, dashboard, cases, accounting, settings and diagnostics; low-contrast helper text was fixed.
- Tests: Playwright end-to-end smoke and case flows, concurrent sync deduplication, queue stress cases, and a fix so the audit table refreshes after an export.

## 0.6.2
- New `receipts` table: money received for a trailer case, with rial and dollar amounts, receipt type, bank account, date/time, description and creator (migration 0009).
- New `banks` and `bank_lines` tables: bank accounts with all 14 accounting fields, and statement lines with debit/credit and reason (migration 0010).
- Expenses and receipts accept `amount_usd` and `exchange_rate`. When the dollar amount is empty, it is computed as rial / rate.
- Expenses accept `bank_account`; trailer cases accept `cargo_type`.
- API: create, edit, delete, list, and idempotent retry by `client_uuid` for receipts; CRUD for banks and bank lines.
- The accounting export now fills `Receipts`, `Banks` and `BankLines`, writes cargo type, dollar amount and bank account, and computes `receipts_total` and `net_amount` in `Summary` from real receipts.
- GitHub Actions workflow `.github/workflows/ci.yml` runs the backend pytest suite, the frontend Vitest suite and the frontend build (`tsc -b && vite build`) on every push and pull request. The Android APK now takes versionName and versionCode from `frontend/package.json`, so the package version stays in one place. An optional job builds the Android debug APK and keeps it as an artifact. A second optional job builds a release-signed APK when the signing secrets are set, and `scripts/build_android_release.sh` (with a `.bat` wrapper) does the same on a local machine.
- Frontend tests with Vitest and Testing Library cover the receipt create and edit forms (rial, dollar, exchange rate, bank account, description). `scripts/test_all.sh` (or `scripts/test_all.bat`) runs them together with the backend pytest suite.

## 0.6.1
- Single-user edition no longer synchronises anything: the screens save straight to the dedicated database and read it back after every change (no device copy, no sync queue, no conflicts). The sync page, queue badge and sync button are gone from this edition; the multi-user/Android builds keep their offline queue.
- The case list loads every unfinished trailer plus the 1500 most recent finished ones (the old 500-trailer cut-off no longer applies to the single-user edition).
- Editing an expense uses an inline editor; `window.prompt()` is not available in Electron, so the old dialog never opened on the Windows app.
- Unsent items left in an earlier device queue are reported once instead of being ignored silently.

## 0.6.0
- Single-user edition (now the default for the Windows desktop app): one person uses every feature with their own dedicated database `<userData>/single/gomrok-single.sqlite3` (documents, exports and logs live in the same folder). `GOMROK_EDITION=multi` starts the earlier multi-user desktop layout.
- The owner (the bootstrap ADMIN) is signed in automatically through `POST /api/auth/local-session` (loopback only, needs the per-launch secret the desktop shell shares with the page). Optional app lock (`PUT /api/single-user/lock`) turns automatic sign-in off; it needs a changed password.
- Steps that needed a second person are collapsed: the owner builds accounting batches into their own inbox (recipient = owner) and deletes a trailer directly with a reason (`POST /api/cases/{id}/delete-now`, still recorded as an approved deletion request + audit entry). User management, phone-transfer and phone-import screens are hidden; `/api/users` answers 409.
- First start on a PC that used the multi-user desktop app copies (never moves) its database, documents and exports into the single-user folder.
- Only one window can run at a time (single-instance lock). SQLite connections wait up to 8 s on a lock.
- Tests: `backend/tests/test_single_user.py`, `scripts/legacy_import.test.cjs`.

## 0.5.0
- Accounting inbox: each batch is sent to one chosen accountant with tags and a note; accountants see only their own inbox, filterable by tag.
- Senders choose which ready trailers go into a batch.
- Trailer deletion: accountant requests it with a reason, admin approves or rejects; approval removes the trailer, its expenses and documents (recorded in the audit log).
- Migration 0008 (desktop databases are upgraded automatically on start).

# تغییرات

## 0.4.0
- هر پرونده تریلی فقط دکمه‌های مجاز برای نقش کاربر و وضعیت پرونده را نشان می‌دهد و «مرحله بعد» را می‌گوید (ثبت‌کننده ← کاربر محوطه ← حسابداری).
- تنظیمات پشتیبان‌گیری: پشتیبان خودکار با فاصله زمانی، پوشه ذخیره، تعداد نسخه‌های نگه‌داشته و گزینه شامل‌کردن اسناد؛ دکمه پشتیبان فوری در پوشه.
- نمایش خطاها: پیام خطای قابل فهم بالای صفحه، کد پیگیری برای خطاهای سرور، و بخش «گزارش خطاهای برنامه» برای مدیر.

## 0.3.9
- رفع مشکل دکمه «شروع عملیات» در پرونده‌های تریلی: پرونده‌های ذخیره‌شده روی دستگاه ابتدا به سرور ارسال می‌شوند و نسخه به‌روز پرونده پیش از تغییر وضعیت از سرور خوانده می‌شود.

## 0.3.8
- Fix: accounting package button on Windows. Time-zone data is now bundled (--collect-all tzdata) and the server falls back to UTC+03:30 if it is missing, instead of failing with a server error.
- Windows app saves generated files to Downloads\Gomrok and opens the folder; save failures show an error.
- Clearer error message when building the accounting package fails.

## 0.3.7
- مدیر سیستم: ایجاد کاربر، تعیین و تغییر رمز، تعیین نقش؛ هر کاربر شناسه یکتای قابل‌نمایش دارد (U-0001) و با رمز خودش وارد می‌شود. بخش «حساب من» برای تغییر رمز توسط خود کاربر اضافه شد.
- کنترل نمایش بخش‌ها/افزونه‌ها: مدیر هر بخش منو را برای همه خاموش می‌کند، فقط برای کاربران انتخاب‌شده نمایش می‌دهد یا برای هر کاربر بخش‌های مجاز را تعیین می‌کند (مهاجرت 0007، جدول app_settings).
- پلاک: ورود پلاک ایرانی در کادرهای جدا (۲ رقم، حرف فارسی از فهرست، ۳ رقم، کد ایران) و پلاک ترانزیت/خارجی با حروف لاتین؛ نمایش پلاک چپ‌به‌راست ثابت و دیگر ترتیب آن به‌هم نمی‌ریزد.
- تصاویر پیش از ذخیره به اندازه استاندارد (حداکثر ۱۶۰۰ پیکسل، JPEG) کوچک می‌شوند تا فضای سیستم پر نشود.
- هشدار ثبت هزینه تکراری برای همان تریلی؛ پس از تأیید کاربر ثبت ادامه می‌یابد.
- ریز هزینه‌های تریلی انتخاب‌شده زیر فرم ثبت هزینه نمایش داده می‌شود؛ پرونده فعال با پلاک استاندارد نمایش داده می‌شود.
- گزارش‌های Excel و بسته حسابداری: تاریخ شمسی و ساعت در ستون‌های جدا.
- نام فایل‌های بارگذاری‌شده، پشتیبان، گزارش و بسته حسابداری شامل تاریخ و ساعت شمسی است (مثلاً 14050908-065600).
- پشتیبان‌گیری کامل از داخل برنامه (مدیر): همه جدول‌ها + اسناد در یک ZIP.
- ثبت ورود، ورود ناموفق، خروج، تغییر رمز و تغییرات سیستم در گزارش رویدادها؛ نمایش آن برای مدیر.
- رفع خطای نسخه ویندوز: دکمه «ساخت بسته Excel + ZIP» در ارسال حسابداری و سایر عملیات سرور بدون اینترنت غیرفعال می‌ماند؛ نسخه ویندوز به سرویس داخلی خودش وصل است و اکنون بدون اینترنت هم کار می‌کند.

## 0.3.6
- همه اعداد و مبالغ در برنامه سه‌رقم‌سه‌رقم با کاما جدا می‌شوند (مثلاً ۱,۵۰۰,۰۰۰ ریال)؛ کادر ورود مبلغ هنگام تایپ کاما می‌گذارد و ستون‌های مبلغ در خروجی Excel قالب `#,##0` دارند.
- Docker: مسیرهای `backend/Dockerfile` با context ریشه اصلاح شد؛ پوشه‌های exports، logs و config با مالکیت appuser ساخته می‌شوند؛ `ai-settings.json` و `backend.log` روی volume هستند و API خودش گزارش سرویس را می‌نویسد.
- فایل `.env.example` اضافه شد و همه دستورهای Compose با `--env-file .env` اجرا می‌شوند.
- `PATCH /cases` با `tractor_plate` یا `entry_at` برابر null اکنون ۴۲۲ می‌دهد نه ۵۰۰؛ حداکثر طول همه فیلدهای ورودی با ستون‌های دیتابیس همسان شد.
- یک سند (رسید مشترک) می‌تواند به چند هزینه یک پرونده وصل شود (مهاجرت 0006)؛ دیگر پرونده‌ای به‌خاطر آن در «آماده حسابداری» گیر نمی‌کند.
- صف همگام‌سازی: یک تعارض فقط عملیات وابسته به همان پرونده/هزینه را نگه می‌دارد؛ برای همه انواع تعارض «بررسی با سرور» و «کنار گذاشتن» وجود دارد؛ هزینه پرونده بسته پیام راه‌حل روشن می‌دهد.
- سند آپلودشده بلافاصله در فهرست مدارک پرونده می‌ماند (truck_case_id)؛ کلید Idempotency خروجی حسابداری تا موفقیت حفظ می‌شود.
- `X-Device-ID` در `audit_logs.device_id` ثبت می‌شود؛ CORS سرآیندهای خروجی را expose می‌کند.
- رابط کاربری: ویرایش و غیرفعال‌سازی دسته هزینه، اصلاح و حذف هزینه، دکمه‌های بازگشت وضعیت پرونده.
- نسخه دسکتاپ تریگرهای append-only جدول audit_logs و تغییر قید اسناد را هم اعمال می‌کند.
- تست‌ها دیگر فایل ZIP در `backend/var/exports` نمی‌سازند و ZIPهای قبلی حذف شدند.
- اصلاحات جزئی: پارسر مبلغ فاصله را می‌پذیرد، بازه گزارش تا ۲۳:۵۹:۵۹ روز آخر است، مقایسه environment حساس به حروف نیست، کد مرده حذف شد، شناسه دستگاه یکسان شد، مسیرهای Service Worker و manifest نسبی شدند و در Electron ثبت نمی‌شود، ورود بسته انتقال entry_at و نام دسته را حفظ می‌کند، ایندکس تکراری idempotency_key حذف شد، اسکریپت‌های اندروید یکسان شدند، tzdata صریح اضافه شد، نسخه‌ها و مستندات به 0.3.6 همسان شدند.

## 0.3.4
- گزارش شکست ساخت ویندوز و اندروید اکنون مرحله ناموفق، کد خروج، راهکار پیشنهادی متناسب با خطا، آخرین خطوط لاگ و مسیر فایل‌ها را در `build-logs` نشان می‌دهد.
- ساخت کاملاً جداگانه با `build_windows_only.bat` و `build_android_only.bat` اضافه شد؛ ساخت ویندوز JDK/SDK و ساخت اندروید Python را بررسی نمی‌کند. نام قبلی `build_apk_only.bat` هم حفظ شده است.
- مراحل اصلی PyInstaller، بسته‌بندی Electron، Capacitor و Gradle در لاگ علامت‌گذاری شدند تا مرحله دقیق شکست قابل تشخیص باشد.
- رفع خطای پایانی ساخت ویندوز: بررسی خروجی دیگر به نام نسخه 0.3.2 وابسته نیست و فایل نسخه‌دار `Gomrok-Management-0.3.4-Setup.exe` را می‌پذیرد؛ خروجی خالی یا چند فایل نصب مبهم نیز رد می‌شود.
- رفع صفحه سفید نسخه ویندوز: مسیر فایل‌های برنامه نسبی شد و نسخه دسکتاپ مستقیماً به سرویس داخلی خودش وصل می‌شود.
- بخش «عیب‌یابی» برای مدیر: بررسی فایل و اجرای سرویس داخلی، اتصال، دیتابیس و پوشه‌ها همراه با راهکار؛ «عیب‌یابی اتصال» در صفحه ورود.
- تحلیل هوشمند گزارش خطای سرویس با هوش مصنوعی (نیازمند اینترنت و کلید سرویس).
- اگر سرویس داخلی اجرا نشود، برنامه دیگر بسته نمی‌شود تا عیب‌یابی قابل مشاهده باشد. ورود در نسخه ویندوز بدون اینترنت هم ممکن است.
- نام کاربری و رمز اولیه مدیر در همه حالت‌ها `admin` / `admin` شد.

## اصلاح مسیر سرویس نسخه ویندوز — ۲۰۲۶/۱۱/۲۸
- PyInstaller قبلاً خروجی را در `dist/gomrok-backend` می‌ساخت، اما نصب‌کننده از `backend/dist/gomrok-backend` کپی می‌کرد؛ مسیرهای dist، build و spec اکنون صریح تنظیم شده‌اند.
- وجود فایل `gomrok-backend.exe` و پوشه runtime پیش از ساخت نصب‌کننده و پس از بسته‌بندی بررسی می‌شود؛ خروجی‌های قدیمی نصب‌کننده نیز پاک می‌شوند.
- آزمون‌های مستقل برای کنترل بسته سرویس اضافه شد؛ ساخت و نصب واقعی ویندوز در محیط فعلی قابل آزمایش نیست.

## 0.3.3
- رفع خطای دکمه «همگام‌سازی»: قبلاً رویداد کلیک به‌جای شناسه کاربر ارسال می‌شد و هیچ عملیاتی از صف ارسال نمی‌شد.
- رفع خطاهای TypeScript که اجرای `npm run build` را متوقف می‌کرد (شمارش صف و ذخیره بسته انتقال).
- Service Worker دیگر پاسخ‌های خطا (404/500) را در cache ذخیره نمی‌کند.
- Build واقعی فرانت‌اند (tsc + vite) و ۲۴ تست بک‌اند با موفقیت اجرا شدند.
- حذف فایل‌های آزمایشی var/exports از بسته.


## 0.3.2 — اصلاح اسکریپت‌های ساخت APK/EXE
- رفع علت توقف بی‌صدای ساخت: فراخوانی `npm` (که فایل `npm.cmd` است) بدون `call` باعث می‌شد اجرای BAT بعد از `npm --version` متوقف شود.
- رفع خطای TypeScript در `npm run build` (نبود تعریف `vite/client` برای `import.meta.env`) با افزودن `src/vite-env.d.ts`.
- خاموش‌کردن delayed expansion در اسکریپت‌های فرزند؛ علامت `!` در دستور PowerShell هنگام اجرا از BAT اصلی حذف می‌شد.
- انتقال تنظیم cleartext مانیفست به `scripts/configure_android.ps1`؛ برای نشانی HTTPS مقدار cleartext خاموش می‌ماند.
- ساخت وب (`npm run build`) پیش از `cap add android`، و خاموش‌کردن telemetry تعاملی Capacitor.
- بررسی مسیر پروژه (حروف غیرانگلیسی در مسیر ممنوع)، بررسی JAVA_HOME، اعتبارسنجی نشانی API و پذیرش خودکار لایسنس SDK.
- ساخت EXE و APK مستقل شدند؛ گزینه `build_apk_only.bat` برای ساخت فقط APK اضافه شد. پایان‌های خط BAT به CRLF اصلاح شد.

## 0.3.1 - گردش کار بررسی و تأیید بسته گوشی
- افزودن صفحه «ارسال اطلاعات روزانه» در کلاینت؛ بسته شامل پرونده‌های محلی جدید/ارسال‌نشده و وابستگی‌های آن‌ها است.
- افزودن صفحه رایانه برای Import غیرمخرب و پیش‌نمایش پرونده‌ها و اسناد.
- افزودن بررسی/اصلاح فیلدهای پرونده، راننده، صاحب بار و هزینه پیش از تأیید.
- افزودن تأیید تکی، تأیید گروهی، رد پرونده و تلاش مجدد برای عملیات ناقص.
- افزودن endpointهای اصلاح راننده و صاحب بار همراه ثبت Audit Log.
- رمزگذاری بسته انتقال با AES-256-GCM و PBKDF2-SHA256؛ رد رمز اشتباه و فایل دستکاری‌شده.
- افزودن IndexedDB store مستقل برای پرونده‌های واردشده و ارتقای schema به نسخه 2.
- جلوگیری از همگام‌سازی خودکار روزانه در Android؛ گوشی تا زمان ساخت بسته داده‌ها را محلی نگه می‌دارد.
- تصریح شد ارسال مستقیم Wi-Fi/اینترنت و رمزگذاری سرتاسری بسته هنوز در این نسخه تکمیل نشده‌اند.

## 0.3.2 — تکمیل ساختار بسته‌بندی
- افزودن نقطه ورود سرویس API دسکتاپ برای بسته‌بندی PyInstaller.
- اجرای خودکار API محلی همراه Electron، تولید کلید JWT اختصاصی نصب و ذخیره داده‌ها در AppData.
- اصلاح اسکریپت ساخت EXE برای bundle کردن backend و اصلاح build env اندروید.
- مستندسازی پیش‌نیازها، مسیر خروجی و مرزهای آزمون واقعی.

## 0.3.2 - Build automation refinement
- Added stricter combined Windows/Android build preflight and artifact checks.
- Added PyInstaller hidden-import/submodule collection for the dynamically loaded FastAPI application.
- Added Android manifest cleartext configuration for explicitly trusted LAN HTTP deployments; HTTPS remains recommended.
- Added Persian build guide and explicit distinction between compilation and real-device testing.

## 0.3.5
- Windows app: older installs get the admin password reset to `admin` once on first launch after updating; later password changes are kept.
