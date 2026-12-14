# راهنمای نصب و استقرار

## ۱. توسعه محلی ویندوز

پیش‌نیازها: Python 3.11+، Node.js 20+ و npm. برای اجرای توسعه، `scripts/start_dev_windows.bat` را اجرا کنید. این اسکریپت بک‌اند را با SQLite محلی و فرانت‌اند را با Vite اجرا می‌کند؛ این مسیر فقط توسعه/تست است و جایگزین PostgreSQL عملیاتی چندکاربره نیست.

نشانی‌های معمول:

| سرویس | نشانی |
|---|---|
| React/Vite | http://127.0.0.1:5173 |
| FastAPI | http://127.0.0.1:8000 |
| Swagger/OpenAPI | http://127.0.0.1:8000/docs |
| آمادگی دیتابیس | http://127.0.0.1:8000/ready |

حساب `admin` با رمز `admin` صرفاً برای توسعه محلی است. آن را در شبکه سازمانی یا محیط عملیاتی استفاده نکنید.

برای نصب وابستگی‌ها و build واقعی فرانت‌اند روی Windows با اینترنت فعال، `scripts/build_windows.bat` را اجرا کنید. موفقیت این اسکریپت در همین تحویل از قبل ادعا نشده است.

## ۲. استقرار چندکاربره PostgreSQL

تمام فرمان‌ها از ریشه پروژه اجرا شوند.

### تنظیم اسرار

```powershell
Copy-Item .env.example .env
```

با OpenSSL سه مقدار تصادفی مستقل بسازید:

```bash
openssl rand -hex 32
openssl rand -hex 32
openssl rand -hex 32
```

از آن‌ها برای `POSTGRES_PASSWORD`، `JWT_SECRET_KEY` و `BACKUP_ENCRYPTION_KEY` استفاده کنید. رمز اولیه مدیر به‌صورت پیش‌فرض `admin` است (`BOOTSTRAP_ADMIN_PASSWORD`)؛ پس از اولین ورود آن را تغییر دهید. `CORS_ORIGINS` را فقط به دامنه‌های واقعی برنامه محدود کنید. فایل `.env` را در Git، ایمیل عمومی یا پیام‌رسان قرار ندهید.

### TLS

گواهی TLS در مسیرهای زیر قرار گیرد:

- `deployment/certs/fullchain.pem`
- `deployment/certs/privkey.pem`

برای localhost می‌توان از گواهی خودامضا فقط در تست داخلی استفاده کرد؛ این روش برای اینترنت عمومی مناسب نیست. تمدید گواهی ACME/Let's Encrypt در این نسخه خودکار نشده است.

### راه‌اندازی

```bash
docker compose --env-file .env -f deployment/docker-compose.yml up -d --build
docker compose --env-file .env -f deployment/docker-compose.yml ps
docker compose --env-file .env -f deployment/docker-compose.yml logs -f api
```

PostgreSQL باید healthy شود؛ سپس API ابتدا `alembic upgrade head` را اجرا و FastAPI را بالا می‌آورد. Health check کانتینر API مسیر `/ready` را کنترل می‌کند که اتصال دیتابیس را نیز می‌آزماید. Nginx پورت‌های ۸۰ و ۴۴۳ را منتشر می‌کند و HTTP را به HTTPS هدایت می‌کند.

**این استقرار در محیط فعلی ساخته و اجرا نشده است**؛ Docker و PostgreSQL در این ماشین موجود نبودند. پیش از استفاده عملیاتی، build را در staging انجام دهید.

### استقرار با image آماده (GHCR)

هر push به `main` و هر tag با نام `v*` سه image را در GitHub Container Registry می‌سازد و منتشر می‌کند:

- `ghcr.io/aheidari89-art/gomrok-management-api`
- `ghcr.io/aheidari89-art/gomrok-management-web`
- `ghcr.io/aheidari89-art/gomrok-management-backup`

برای استقرار بدون build روی سرور، از image آماده استفاده کنید:

```bash
docker compose --env-file .env -f deployment/docker-compose.yml pull
docker compose --env-file .env -f deployment/docker-compose.yml up -d --no-build
```

برای نسخهٔ مشخص، `GOMROK_IMAGE_TAG` را برابر tag بگذارید (نمونه: `GOMROK_IMAGE_TAG=v0.6.6`). مقدار پیش‌فرض `latest` است. اگر imageها در جای دیگری منتشر می‌شوند، `GOMROK_REGISTRY` را تنظیم کنید.

**دسترسی به بسته‌ها:** بسته‌های GHCR به‌صورت پیش‌فرض **خصوصی** ساخته می‌شوند. اگر سرور بدون ورود `pull` می‌کند، در GitHub وارد صفحهٔ هر package شوید و Visibility را Public کنید. اگر خصوصی بمانند، با توکنی که دسترسی `read:packages` دارد وارد شوید:

```bash
echo "$GHCR_TOKEN" | docker login ghcr.io -u aheidari89-art --password-stdin
docker compose --env-file .env -f deployment/docker-compose.yml pull
```

توکن را در چت، فایل پروژه یا Git نگذارید.

imageها فعلاً فقط برای `linux/amd64` ساخته می‌شوند.

### پایش آمادگی و هشدار

دو مسیر برای پایش وجود دارد:

- `GET /api/health` فقط زنده بودن سرویس را نشان می‌دهد و به دیتابیس دست نمی‌زند. برای liveness probe مناسب است.
- `GET /ready` آمادگی واقعی را نشان می‌دهد: اتصال دیتابیس و قابل‌نوشتن بودن پوشهٔ Documents و Exports. اگر هر مورد خراب باشد، پاسخ `503` با جزئیات است.

نمونهٔ پاسخ سالم:

```json
{"status":"ready","database":"connected","checks":{"database":"connected","upload_dir":"writable","export_dir":"writable"},"version":"0.6.6"}
```

برای هشدار خودکار، در GitHub یک متغیر به نام `GOMROK_HEALTH_URL` با نشانی عمومی `/ready` تنظیم کنید (نمونه: `https://gomrok.example.com/ready`). گردش‌کار «Uptime check» هر ۱۰ دقیقه این نشانی را سه بار می‌آزماید. در صورت خرابی، یک issue با برچسب `incident` می‌سازد و آن را به‌روز می‌کند. پس از بازگشت سرویس، همان issue بسته می‌شود.

برای هشدار بیرون از GitHub، secret به نام `GOMROK_ALERT_WEBHOOK` را به یک webhook سازگار با Slack (Mattermost/Rocket.Chat) تنظیم کنید. بدون این دو مقدار، گردش‌کار با پیام skip متوقف می‌شود.

## ۳. پشتیبان‌گیری و بازیابی

سرویس پشتیبان روزانه سه مورد را تهیه می‌کند: dump دیتابیس PostgreSQL، پوشه Documents و آرشیوهای حسابداری (`exports`). فایل‌ها با AES-256-CBC/PBKDF2 رمز می‌شوند و برای هر فایل HMAC-SHA256 مجزا ثبت می‌شود. SHA-256 فایل‌های رمز‌شده نیز در manifest متنی بسته پشتیبان نوشته می‌شود. نگهداری پیش‌فرض ۱۴ روز است.

کلید `BACKUP_ENCRYPTION_KEY` را جدا از سرور در محل امن نگهداری کنید. اگر کلید از دست برود، بازیابی backup ممکن نیست. پشتیبان باید به میزبان/فضای ذخیره‌سازی مستقل نیز کپی شود؛ volume محلی به‌تنهایی در برابر خرابی کامل میزبان کافی نیست.

بررسی ابزارهای رمزگذاری و HMAC با فایل ساختگی:

```bash
./scripts/test_backup_integrity.sh
```

### بازیابی کامل

این عملیات destructive است و schema دیتابیس و پوشه‌های Documents/Exports را جایگزین می‌کند. ابتدا از وضعیت جاری نسخه جداگانه بگیرید، کاربران را از برنامه خارج کنید و زمان توقف را اعلام کنید.

```bash
# نمونه: timestamp نام فایل‌های پشتیبان را دقیق جایگزین کنید
STAMP=20261109T020000Z

docker compose --env-file .env -f deployment/docker-compose.yml stop api web backup

docker compose --env-file .env -f deployment/docker-compose.yml run --rm --no-deps \
  --entrypoint /usr/local/bin/restore_backup.sh backup "$STAMP"

docker compose --env-file .env -f deployment/docker-compose.yml up -d api web backup
```

اسکریپت پیش از هرگونه حذف، وجود backup و HMAC هر سه فایل را بررسی می‌کند، سپس رمزگشایی و صحت gzip/tar را می‌آزماید. پس از بازیابی، لاگ API، شمار رکوردهای پرونده و وجود فایل‌های پیوست و آرشیو را کنترل کنید. در این محیط restore واقعی روی PostgreSQL انجام نشده است؛ تمرین staging قبل از Go-Live اجباری است.

## ۴. نصب PWA

بعد از انتشار با HTTPS، Chrome اندروید می‌تواند برنامه را Install/Add to Home screen کند و Edge/Chrome دسکتاپ نیز گزینه Install App دارد. Service Worker پوسته برنامه و IndexedDB داده عملیاتی محلی و صف را نگهداری می‌کنند.

این نسخه دو راه نصب دارد: PWA در مرورگر (همین بخش) و APK اندروید که با `scripts\build_android_debug.bat` یا `scripts/build_android_release.sh` ساخته می‌شود. برای ساخت APK و اتصال آن به سرور، بخش «۶. اتصال گوشی از Wi-Fi» را ببینید. فایل AAB برای Google Play ساخته نمی‌شود. نصب و چرخه عمر آفلاین باید روی دستگاه‌های واقعی سازمان آزمایش شود.

## ۵. به‌روزرسانی

1. backup بگیرید.
2. بسته جدید را در محیط staging جایگزین و `docker compose ... up -d --build` را اجرا کنید.
3. Migration و log را بررسی کنید.
4. login نقش‌ها، ثبت پرونده آزمایشی، هزینه، پیوست، ارسال ZIP و دریافت حسابداری را کنترل کنید.
5. بعد از تأیید، نسخه را به production منتقل کنید.

## ۶. اتصال گوشی از Wi-Fi

این بخش برای آزمون و استفادهٔ محلی است: رایانه سرور و گوشی روی یک شبکهٔ Wi-Fi هستند و کابل لازم نیست.

### ۱. نشانی رایانه

در رایانه `ipconfig` را اجرا کنید و IPv4 کارت Wi-Fi را بردارید. نمونه: `10.48.129.145`. گوشی و رایانه باید در یک شبکه باشند.

### ۲. اجرای API روی شبکه

API را روی همهٔ رابط‌ها بالا بیاورید تا گوشی بتواند به آن برسد:

```bash
cd backend
DATABASE_URL="sqlite:///./dev_gomrok.sqlite3" \
CORS_ORIGINS="https://localhost,http://localhost" \
./.venv/Scripts/uvicorn.exe app.main:app --host 0.0.0.0 --port 8000
```

صفحهٔ برنامه در WebView با مبدأ `https://localhost` باز می‌شود، پس `https://localhost` باید در `CORS_ORIGINS` باشد.

### ۳. قاعدهٔ دیوار آتش ویندوز

پنجرهٔ PowerShell را **به‌عنوان مدیر** باز کنید و این فرمان را اجرا کنید. محدودهٔ شبکه را با شبکهٔ خودتان عوض کنید:

```powershell
netsh advfirewall firewall add rule name="Gomrok API 8000" dir=in action=allow protocol=TCP localport=8000 remoteip=10.48.129.0/24
```

- اگر نشانی رایانه عوض شود، قاعده دیگر کار نمی‌کند؛ قاعده را پاک کنید و با نشانی تازه بسازید:
  `netsh advfirewall firewall delete rule name="Gomrok API 8000"`
- قاعده فقط به شبکهٔ محلی اجازه می‌دهد، نه به اینترنت.
- بدون این قاعده، گوشی پیام «سرور در دسترس نیست» می‌گیرد، حتی وقتی سرور روشن است.

### ۴. آزمون پیش از ساخت APK

در مرورگر گوشی این نشانی را باز کنید:

```
http://10.48.129.145:8000/api/health
```

پاسخ JSON با `"status": "ok"` باید دیده شود. اگر باز نشد، دیوار آتش یا شبکه را بررسی کنید. برای آزمون با کابل، `adb reverse tcp:8000 tcp:8000` هم کار می‌کند، ولی برای Wi-Fi لازم نیست.

### ۵. ساخت APK با نشانی LAN

نشانی `localhost` یا `127.0.0.1` روی گوشی کار نمی‌کند. اسکریپت‌ها همین را رد می‌کنند.

در `cmd`:

```bat
set "VITE_API_BASE_URL=http://10.48.129.145:8000/api"
scripts\build_android_debug.bat
```

در Git Bash، برای نسخهٔ ریلیز:

```bash
VITE_API_BASE_URL="http://10.48.129.145:8000/api" bash scripts/build_android_release.sh
```

خروجی در `dist` است: `Gomrok-Management-Android-debug.apk` یا `Gomrok-Management-Android-release.apk`. سپس با `adb install -r <file>` نصب کنید، یا فایل را روی گوشی بفرستید.

### ۶. بررسی allowMixedContent

صفحهٔ برنامه با `https://localhost` باز می‌شود و API با `http://` است، پس این درخواست «محتوای مخلوط» است. WebView فقط وقتی آن را می‌فرستد که این پرچم روشن باشد:

```bash
grep allowMixedContent frontend/android/app/src/main/assets/capacitor.config.json
```

باید `"allowMixedContent": true` باشد. اگر `false` باشد، برنامه روی گوشی «سرور در دسترس نیست» نشان می‌دهد، در حالی که مرورگر همان گوشی نشانی را باز می‌کند. در این حالت `VITE_API_BASE_URL` را تنظیم کنید و دوباره `npx cap sync android` یا یکی از اسکریپت‌های ساخت را اجرا کنید.

هر دو اسکریپت ساخت این مقدار را خودشان بررسی می‌کنند و اگر `false` باشد با پیام `[ERROR]` می‌ایستند.

این روش HTTP فقط برای شبکهٔ محلی مورد اعتماد است. برای استقرار واقعی از HTTPS با گواهی معتبر استفاده کنید.
