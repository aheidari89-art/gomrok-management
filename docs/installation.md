# راهنمای نصب و استقرار

## ۱. توسعه محلی ویندوز

پیش‌نیازها: Python 3.11+، Node.js 22+ و npm. برای اجرای توسعه، `scripts/start_dev_windows.bat` را اجرا کنید. این اسکریپت بک‌اند را با SQLite محلی و فرانت‌اند را با Vite اجرا می‌کند؛ این مسیر فقط توسعه/تست است و جایگزین PostgreSQL عملیاتی چندکاربره نیست.

نشانی‌های معمول:

| سرویس | نشانی |
|---|---|
| React/Vite | http://127.0.0.1:5173 |
| FastAPI | http://127.0.0.1:8000 |
| Swagger/OpenAPI | http://127.0.0.1:8000/docs |
| آمادگی دیتابیس | http://127.0.0.1:8000/ready |

حساب `admin` با رمز `admin` صرفاً برای توسعه محلی است. آن را در شبکه سازمانی یا محیط عملیاتی استفاده نکنید.

برای نصب وابستگی‌ها و build واقعی فرانت‌اند روی Windows با اینترنت فعال، `scripts/build_windows.bat` را اجرا کنید. موفقیت این اسکریپت در همین تحویل از قبل ادعا نشده است.

## ۲. استقرار روی هاست/VPS با Docker Compose

روش رسمی استقرار، یک سرور مجازی لینوکس (VPS) با Docker Engine و Docker Compose است. هاست اشتراکی/cPanel معمولی که Docker ندارد این بسته را اجرا نمی‌کند؛ در آن صورت باید یک VPS تهیه کنید. همهٔ فرمان‌ها از ریشه پروژه (نمونه: `/opt/gomrok`) اجرا می‌شوند.

### ۲.۱ پیش‌نیازها

- VPS با Ubuntu 22.04/24.04 (یا Debian 12) و دسترسی `sudo`.
- دامنه با رکورد `A` (و در صورت نیاز `AAAA`) که به IP سرور اشاره کند. پیش از ادامه با `dig +short your-domain.ir` درست بودن آن را ببینید.
- پورت‌های `80/tcp` و `443/tcp` در فایروال/پنل ابری باز باشند. پورت `5432` نباید از اینترنت باز شود؛ در compose منتشر نمی‌شود.
- نصب Docker:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
# یک بار خارج و دوباره وارد شوید، سپس:
docker --version && docker compose version
```

پروژه را با `git clone` یا `scp` در `/opt/gomrok` قرار دهید.

### ۲.۲ ساخت فایل `.env`

```bash
cd /opt/gomrok
cp .env.example .env
chmod 600 .env
```

سه مقدار تصادفی جدا با `openssl rand -hex 32` بسازید و در `.env` بگذارید:

```ini
POSTGRES_PASSWORD=<مقدار تصادفی اول>
JWT_SECRET_KEY=<مقدار تصادفی دوم؛ حداقل ۴۸ نویسه>
BACKUP_ENCRYPTION_KEY=<مقدار تصادفی سوم>
BACKUP_OFFSITE_PATH=/mnt/gomrok-offsite-backups
DOMAIN=your-domain.ir
CERTBOT_EMAIL=admin@your-domain.ir
CORS_ORIGINS=https://your-domain.ir
BOOTSTRAP_ADMIN_PASSWORD=<رمز قوی برای مدیر اولیه>
```

- `DOMAIN` را بدون `https://` و بدون مسیر بنویسید.
- `BACKUP_OFFSITE_PATH` باید مسیر از قبل mount‌شده روی دیسک، NFS یا SMB جدا از سرور باشد؛ کانتینر `backup` هر مجموعهٔ رمزشده را در آن هم کپی می‌کند. اگر این مقدار خالی باشد Docker Compose خطا می‌دهد.
- `CORS_ORIGINS` فقط باید دامنه‌های واقعی برنامه باشد.
- مقادیر `POSTGRES_PASSWORD`، `JWT_SECRET_KEY`، `BACKUP_ENCRYPTION_KEY` و `BOOTSTRAP_ADMIN_PASSWORD` نباید شامل `CHANGE_ME` باشند؛ `BACKUP_ENCRYPTION_KEY` باید حداقل ۳۲ نویسه باشد و API در production با مقدار نمونه بالا نمی‌آید.
- رمز اولیه مدیر همان `BOOTSTRAP_ADMIN_PASSWORD` است. پس از اولین ورود آن را از پنل کاربران عوض کنید.
- اگر از PostgreSQL بیرونی استفاده می‌کنید و کاربر دیتابیس مجوز `CREATEDB` ندارد، `SYSTEMS_ADMIN_DATABASE_URL` را با یک نقش دارای این مجوز روی همان سرور PostgreSQL تنظیم کنید. اگر این نقش با کاربر برنامه یکی نباشد، مالکیت دیتابیس جدید یا دسترسی ساخت جدول در آن به‌صورت خودکار به کاربر برنامه داده می‌شود. در PostgreSQL داخلی compose، کاربر `POSTGRES_USER` سوپریوزر است و تنظیم اضافه لازم نیست. نشانی‌های `postgresql://` و `postgres://` هم پذیرفته می‌شوند و برنامه خودش درایور نصب‌شدهٔ `psycopg` را انتخاب می‌کند.
- فایل `.env` را در Git، ایمیل یا پیام‌رسان قرار ندهید.

### ۲.۳ گواهی TLS و راه‌اندازی اول

یکی از دو روش زیر را برای آماده بودن imageها انتخاب کنید:

```bash
# الف) build روی سرور
docker compose --env-file .env -f deployment/docker-compose.yml build
# ب) یا دریافت image آماده از GHCR (بخش ۲.۵ را ببینید)
```

TLS با یک فرمان و Let's Encrypt صادر می‌شود:

```bash
bash scripts/setup_tls.sh
```

این اسکریپت ابتدا یک گواهی موقت self-signed می‌سازد تا Nginx بالا بیاید، سپس منتظر آماده شدن Nginx می‌ماند و از طریق `/.well-known/acme-challenge/` گواهی واقعی را می‌گیرد. فایل‌های گواهی ابتدا با نام موقت کپی و فقط پس از موفقیت هر دو جایگزین می‌شوند؛ پیش از reload دستور `nginx -t` اجرا می‌شود. اجرای دوبارهٔ اسکریپت گواهی معتبر را بی‌دلیل تمدید نمی‌کند. مقادیر `DOMAIN` و `CERTBOT_EMAIL` را در `.env` هم درست بگذارید؛ آرگومان‌ها فقط اجرای همان لحظه را تغییر می‌دهند و اسکریپت در صورت اختلاف هشدار می‌دهد. دامنه و ایمیل را می‌توان به‌صورت آرگومان هم داد:

```bash
bash scripts/setup_tls.sh your-domain.ir admin@your-domain.ir
```

نکته‌ها:

- درست پیش از اجرا، DNS دامنه باید به IP سرور برسد و پورت ۸۰ از اینترنت باز باشد.
- اگر از Cloudflare استفاده می‌کنید، برای صدور اولیه رکورد را DNS-only (ابر خاکستری) بگذارید؛ بعد از موفقیت می‌توانید Proxy را روشن و حالت SSL را Full (strict) کنید.
- اگر گواهی معتبر دیگری دارید (مثلاً Cloudflare Origin)، فقط `fullchain.pem` و `privkey.pem` را در `deployment/certs/` بگذارید و `docker compose ... up -d web` را اجرا کنید.
- تمدید خودکار: این خط را با `crontab -e` (کاربر root) اضافه کنید:

```cron
17 3 * * 1 cd /opt/gomrok && bash scripts/renew_tls.sh >> /var/log/gomrok-tls.log 2>&1
```

برای بررسی تمدید، یک بار `bash scripts/renew_tls.sh` را دستی اجرا کنید. اگر `DOMAIN` را عوض کردید، با `docker compose --env-file .env -f deployment/docker-compose.yml up -d --force-recreate web` کانتینر Nginx را بازسازی کنید. اسکریپت تمدید وجود پوشهٔ گواهی و فایل `deployment/certbot-conf/renewal/$DOMAIN.conf` را بررسی می‌کند و پس از تمدید فقط اگر `web` در حال اجرا باشد، `nginx -t` و reload را انجام می‌دهد.

### ۲.۴ بررسی سلامت و ورود اولیه

```bash
docker compose --env-file .env -f deployment/docker-compose.yml ps
docker compose --env-file .env -f deployment/docker-compose.yml logs -f api
curl -fsS https://your-domain.ir/ready
```

پاسخ سالم باید `status: "ready"` و `database: "connected"` داشته باشد. Nginx مسیر `/ready` را مستقیماً به API می‌فرستد. سپس:

1. `https://your-domain.ir` را باز کنید و با `BOOTSTRAP_ADMIN_USERNAME` و `BOOTSTRAP_ADMIN_PASSWORD` وارد شوید.
2. رمز مدیر را از پنل کاربران عوض کنید.
3. اگر چند سازمان/سیستم جدا لازم دارید، از منوی «سیستم‌ها و سازمان‌ها» سیستم جدید با مدیر مستقل بسازید. هر سیستم دیتابیس PostgreSQL و پوشهٔ اسناد/خروجی مستقل دارد و هر کاربر فقط به یک سیستم تعلق دارد.
4. یک پرونده آزمایشی، هزینه، پیوست و خروجی حسابداری بسازید و دریافت فایل ZIP را کنترل کنید.

**توجه:** استقرار واقعی روی سرور شما از این محیط انجام نشده است؛ این راهنما و فایل‌های آن آماده‌سازی شده‌اند. تمرین در staging و کنترل پشتیبان‌گیری پیش از داده واقعی لازم است.

### ۲.۵ استقرار با image آماده (GHCR)

هر push به `main` و هر tag با نام `v*` سه image را در GitHub Container Registry منتشر می‌کند:

- `ghcr.io/aheidari89-art/gomrok-management-api`
- `ghcr.io/aheidari89-art/gomrok-management-web`
- `ghcr.io/aheidari89-art/gomrok-management-backup`

```bash
docker compose --env-file .env -f deployment/docker-compose.yml pull
bash scripts/setup_tls.sh
```

برای نسخهٔ مشخص، `GOMROK_IMAGE_TAG` را در `.env` برابر tag بگذارید (نمونه: `GOMROK_IMAGE_TAG=v0.6.6`). مقدار پیش‌فرض `latest` است. اگر imageها جای دیگری منتشر می‌شوند، `GOMROK_REGISTRY` را تنظیم کنید.

**دسترسی به بسته‌ها:** بسته‌های GHCR به‌صورت پیش‌فرض خصوصی‌اند. اگر سرور بدون ورود `pull` می‌کند، در GitHub وارد صفحهٔ هر package شوید و Visibility را Public کنید. اگر خصوصی بمانند، با توکنی که دسترسی `read:packages` دارد وارد شوید:

```bash
echo "$GHCR_TOKEN" | docker login ghcr.io -u aheidari89-art --password-stdin
docker compose --env-file .env -f deployment/docker-compose.yml pull
```

توکن را در چت، فایل پروژه یا Git نگذارید. imageها فعلاً فقط برای `linux/amd64` ساخته می‌شوند.

### ۲.۶ فایروال

اگر روی سرور UFW فعال است:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status
```

Docker پورت‌های منتشرشده را خودش مدیریت می‌کند؛ فقط سرویس `web` پورت‌های ۸۰ و ۴۴۳ را منتشر می‌کند و `db` روی شبکهٔ داخلی می‌ماند. اگر فایروال ابری دارید، همان دو پورت را در آن هم باز کنید.

### ۲.۷ پایش آمادگی و هشدار

دو مسیر برای پایش وجود دارد:

- `GET /api/health` فقط زنده بودن سرویس را نشان می‌دهد و به دیتابیس دست نمی‌زند. برای liveness probe مناسب است.
- `GET /ready` آمادگی واقعی را نشان می‌دهد: اتصال دیتابیس، اتصال Redis (اگر `REDIS_URL` تنظیم شده باشد) و قابل‌نوشتن بودن پوشه‌های Documents و Exports. اگر هر مورد خراب باشد، پاسخ `503` با جزئیات است. در Docker سرویس `redis` محدودیت نرخ همهٔ workerها و سیستم‌ها را به‌صورت مشترک نگه می‌دارد.

نمونهٔ پاسخ سالم:

```json
{"status":"ready","database":"connected","checks":{"database":"connected","upload_dir":"writable","export_dir":"writable"},"version":"0.6.21"}
```

برای هشدار خودکار، در GitHub یک متغیر به نام `GOMROK_HEALTH_URL` با نشانی عمومی `/ready` تنظیم کنید (نمونه: `https://your-domain.ir/ready`). گردش‌کار «Uptime check» هر ۱۰ دقیقه این نشانی را سه بار می‌آزماید. در صورت خرابی، یک issue با برچسب `incident` می‌سازد و آن را به‌روز می‌کند. پس از بازگشت سرویس، همان issue بسته می‌شود.

برای هشدار بیرون از GitHub، secret به نام `GOMROK_ALERT_WEBHOOK` را به یک webhook سازگار با Slack (Mattermost/Rocket.Chat) تنظیم کنید. بدون این دو مقدار، گردش‌کار با پیام skip متوقف می‌شود.

درخواست‌های کندتر از `SLOW_REQUEST_MS` در «دیده‌بان خطا» ثبت می‌شوند و فهرست کندترین آن‌ها از `GET /api/admin/errors/slowest` و صفحه دیده‌بان قابل مشاهده است. برای تست بار با حدود ۱۰۰٬۰۰۰ پرونده، شبیه‌سازی ۴۰ کاربر همزمان و تنظیم `API_WORKERS`، استخر اتصال و `POSTGRES_MAX_CONNECTIONS` به `docs/load_testing.md` مراجعه کنید.

## ۳. پشتیبان‌گیری و بازیابی

سرویس `backup` روزانه این موارد را تهیه می‌کند:

- dump دیتابیس اصلی PostgreSQL (`database-<STAMP>.sql.gz.enc`)
- dump همهٔ دیتابیس‌های سیستم‌های جدید در `backups/tenants/tenant-<DB>-<STAMP>.sql.gz.enc`
- پوشهٔ Documents (`documents-<STAMP>.tar.gz.enc`)
- آرشیوهای حسابداری (`exports-<STAMP>.tar.gz.enc`)
- پوشهٔ مشترک حسابداری (`accounting-inbox-<STAMP>.tar.gz.enc`)
- پوشهٔ سیستم‌های جدید شامل اسناد، خروجی‌ها و صندوق حسابداری (`systems-<STAMP>.tar.gz.enc`)

همهٔ فایل‌ها با AES-256-CBC/PBKDF2 رمز می‌شوند، برای هر فایل HMAC-SHA256 جدا ثبت می‌شود و SHA-256 فایل‌های رمزشده در `SHA256-<STAMP>.txt` می‌آید. هر مجموعهٔ کامل در دو جا نگهداری می‌شود: پوشهٔ اصلی `deployment/backups/` روی میزبان و پوشهٔ جداگانهٔ offsite در مسیر `BACKUP_OFFSITE_PATH` (داخل کانتینر `/offsite`). پشتیبان ابتدا در پوشهٔ موقت داخل هر دو مسیر ساخته می‌شود و پس از موفقیت همهٔ مراحل، ابتدا نسخهٔ کامل offsite و سپس نسخهٔ اصلی منتشر می‌شود و `SHA256-<STAMP>.txt` در پایان هر دو قرار می‌گیرد. اگر مسیر offsite با پوشهٔ اصلی یکی باشد یا ساخت/کپی offsite شکست بخورد، اسکریپت با خطا متوقف می‌شود و نسخه‌ای در پوشهٔ اصلی منتشر نمی‌شود. نگهداری پیش‌فرض ۱۴ روز است (`BACKUP_RETENTION_DAYS`) و نگهداری خودکار نسخه‌های قدیمی را در هر دو پوشه به‌صورت کامل، همراه با فایل‌های tenant و HMAC، پاک می‌کند.

پشتیبان دستی:

```bash
docker compose --env-file .env -f deployment/docker-compose.yml exec backup /usr/local/bin/backup_once.sh
```

مسیر `BACKUP_OFFSITE_PATH` باید روی دیسک یا اشتراک شبکه‌ای جدا از سرور (مثلاً NFS/SMB) mount شود؛ پوشهٔ محلی روی همان دیسک سرور در برابر خرابی کامل میزبان محافظت نمی‌کند. کلید `BACKUP_ENCRYPTION_KEY` را جدا از سرور و جدا از پشتیبان‌ها نگه دارید.

### پشتیبان‌گیری خودکار داخل برنامه

تنظیمات «پشتیبان‌گیری خودکار» در سیستم اصلی یک فایل ZIP در پوشه انتخابی می‌سازد. در این فایل دیتابیس، اسناد و خروجی‌ها برای هر سیستم جداگانه نگهداری می‌شوند: دیتابیس اصلی در `data/`، اسناد در `documents/`، خروجی‌ها در `exports/` و صندوق حسابداری در `accounting_inbox/`؛ و برای هر سیستم جدید دیتابیس در `systems/<slug>/data/` و اسناد، خروجی‌ها و صندوق حسابداری به‌ترتیب در `systems/<slug>/documents/`، `systems/<slug>/exports/` و `systems/<slug>/accounting_inbox/`. سیستم‌های جدید بدون تنظیم جداگانه در پشتیبان بعدی سیستم اصلی قرار می‌گیرند. مدیر هر سیستم جدید با دکمه‌های «ساخت نسخه پشتیبان» و «پشتیبان در پوشه، همین حالا» فقط پشتیبان همان سیستم را می‌گیرد. پشتیبان‌گیری خودکار هر سیستم جدید هم طبق تنظیمات خودش (فعال بودن، فاصله زمانی، پوشه و تعداد نسخه‌ها) اجرا می‌شود؛ نام فایل پشتیبان سیستم‌های فرعی شامل شناسه همان سیستم است تا در پوشه مشترک با پشتیبان سیستم‌های دیگر قاطی نشود.

در production کلید `BACKUP_ENCRYPTION_KEY` به کانتینرهای API و worker هم داده می‌شود. پشتیبان‌گیری خودکار و دستی داخل برنامه (بدون رمز عبور) با همین کلید AES-256 رمز می‌شود و اگر نه رمزی داده شود و نه کلیدی تنظیم شده باشد، درخواست پشتیبان‌گیری با خطای ۵۰۳ رد می‌شود تا فایل رمزنشده ساخته نشود. پشتیبان‌های داخل برنامه در `api_backups` (روی سرور) ذخیره می‌شوند؛ برای نگهداری جدا از سرور، «پوشه دوم» را در تنظیمات پشتیبان‌گیری روی مسیر شبکه/دیسک مستقل تنظیم کنید. این پوشه فقط مقصد کپی است و بازیابی خودکار از آن انجام نمی‌شود.

### بازیابی داخل برنامه

در بخش «نسخه پشتیبان» فایل ZIP (در صورت رمزگذاری، همراه با رمز عبور) را انتخاب و «بازیابی از فایل پشتیبان» را بزنید؛ در «تنظیمات پشتیبان‌گیری» هر نسخهٔ ذخیره‌شده دکمهٔ «بازیابی» دارد. مدیر سیستم اصلی می‌تواند پشتیبان همهٔ سیستم‌ها یا پشتیبان یک سیستم را بازیابی کند؛ مدیر هر سیستم فقط پشتیبان همان سیستم را (در غیر این صورت خطای ۴۰۳). پیش از هر تغییر، ساختار ZIP، مسیرها، رمز و محدودهٔ سیستم بررسی می‌شود. دیتابیس هر سیستم در یک تراکنش و با حفظ محدودیت append-only ممیزی جایگزین می‌شود، پوشه‌های اسناد و خروجی فقط وقتی در پشتیبان وجود دارند جایگزین می‌شوند و نشست‌های فعلی کاربران حفظ می‌شود. رویداد `RESTORE_BACKUP` ثبت می‌شود؛ پس از بازیابی صفحه را بازخوانی کنید. اگر پشتیبان ذخیره‌شده یا آپلودی بدون رمز عبور باز شود و `BACKUP_ENCRYPTION_KEY` تنظیم شده باشد، سرور همان کلید را امتحان می‌کند؛ اگر فایل با رمز دیگری ساخته شده باشد، باید همان رمز را وارد کنید.

کلید `BACKUP_ENCRYPTION_KEY` را جدا از سرور در محل امن نگه دارید. اگر کلید از دست برود، بازیابی backup ممکن نیست. کپی offsite اجباری است و با `BACKUP_OFFSITE_PATH` روی دیسک/فضای ذخیره‌سازی مستقل انجام می‌شود؛ volume محلی به‌تنهایی در برابر خرابی کامل میزبان کافی نیست.

بررسی ابزارهای رمزگذاری و HMAC با فایل ساختگی:

```bash
./scripts/test_backup_integrity.sh
```

آزمون اسکریپت‌های واقعی `backup_once.sh` و `restore_backup.sh` با `pg_dump`/`psql` ساختگی (رمزگذاری، کپی offsite، رد دست‌کاری و بازیابی از offsite) و آزمون رمزگذاری پشتیبان داخل برنامه:

```bash
cd backend
PYTHONPATH=. .venv/bin/python -m pytest -q tests/test_backup_scripts.py tests/test_backup_encryption.py
```

تمرین واقعی PostgreSQL نیز در `.github/workflows/backup-drill.yml` تعریف شده است: نسخهٔ پشتیبان می‌گیرد، `/backups` و داده‌ها را پاک می‌کند و از کپی `/offsite` بازیابی می‌کند.

### بازیابی کامل

این عملیات destructive است و schema دیتابیس اصلی و دیتابیس همهٔ سیستم‌ها و پوشه‌های Documents/Exports/Systems/Accounting Inbox را جایگزین می‌کند. ابتدا از وضعیت جاری نسخه جداگانه بگیرید، کاربران را از برنامه خارج کنید و زمان توقف را اعلام کنید.

```bash
# نمونه: timestamp نام فایل‌های پشتیبان را دقیق جایگزین کنید
STAMP=20261109T020000Z

docker compose --env-file .env -f deployment/docker-compose.yml up -d db
docker compose --env-file .env -f deployment/docker-compose.yml stop api web backup

docker compose --env-file .env -f deployment/docker-compose.yml run --rm --no-deps \
  --entrypoint /usr/local/bin/restore_backup.sh backup "$STAMP"

docker compose --env-file .env -f deployment/docker-compose.yml up -d api web backup
```

اگر پوشهٔ اصلی `deployment/backups` از بین رفته باشد، همان بازیابی را از کپی offsite انجام دهید (این پوشه باید روی سرور بازیابی mount باشد):

```bash
docker compose --env-file .env -f deployment/docker-compose.yml run --rm --no-deps \
  -e BACKUPS_DIR=/offsite --entrypoint /usr/local/bin/restore_backup.sh backup "$STAMP"
```

اسکریپت پیش از هرگونه حذف، وجود فایل `SHA256-<STAMP>.txt` و درست بودن SHA-256 همهٔ فایل‌های ثبت‌شده در آن را بررسی می‌کند؛ سپس HMAC همهٔ فایل‌ها (شامل فایل‌های tenant) و صحت gzip/tar را می‌آزماید. پشتیبان‌های بدون این manifest پذیرفته نمی‌شوند؛ پشتیبان‌های ساخته‌شده با اسکریپت‌های قبلی این فایل را دارند. سپس schema دیتابیس اصلی، دیتابیس هر سیستم (در صورت نبودن می‌سازد) و پوشه‌های Documents/Exports/Systems/Accounting Inbox را بازیابی می‌کند. بازیابی هر دیتابیس در یک تراکنش انجام می‌شود تا خطای میانی schema قبلی را از بین نبرد. پشتیبان‌های قدیمی که آرشیو Accounting Inbox ندارند، این پوشه را دست‌نخورده می‌گذارند. اگر دیتابیس اصلی از بین رفته باشد، کانتینر `db` آن را خالی می‌سازد و سپس بازیابی انجام می‌شود.

پس از بازیابی، لاگ API، شمار رکوردهای پرونده در سیستم اصلی و یک سیستم فرعی، و وجود فایل‌های پیوست و آرشیو را کنترل کنید. تمرین restore واقعی روی PostgreSQL در staging پیش از Go-Live اجباری است.

## ۴. نصب PWA

بعد از انتشار با HTTPS، Chrome اندروید می‌تواند برنامه را Install/Add to Home screen کند و Edge/Chrome دسکتاپ نیز گزینه Install App دارد. Service Worker پوسته برنامه و IndexedDB داده عملیاتی محلی و صف را نگهداری می‌کنند.

این نسخه دو راه نصب دارد: PWA در مرورگر (همین بخش) و APK اندروید که با `scripts\build_android_debug.bat` یا `scripts/build_android_release.sh` ساخته می‌شود. برای ساخت APK و اتصال آن به سرور، بخش «۶. اتصال گوشی از Wi-Fi» را ببینید. فایل AAB برای Google Play ساخته نمی‌شود. نصب و چرخه عمر آفلاین باید روی دستگاه‌های واقعی سازمان آزمایش شود.

## ۵. به‌روزرسانی

1. پشتیبان تازه بگیرید: `docker compose --env-file .env -f deployment/docker-compose.yml exec backup /usr/local/bin/backup_once.sh`
2. نسخهٔ جدید را در staging جایگزین کنید.
3. دریافت image یا build مجدد و بالا آوردن سرویس‌ها:

```bash
# با image آماده:
docker compose --env-file .env -f deployment/docker-compose.yml pull
docker compose --env-file .env -f deployment/docker-compose.yml up -d --no-build
# یا با build روی سرور:
docker compose --env-file .env -f deployment/docker-compose.yml up -d --build
```

هنگام شروع، `alembic upgrade head` روی دیتابیس اصلی اجرا می‌شود و API دیتابیس سیستم‌های فرعی ثبت‌شده را هم به آخرین migration می‌رساند. برای برگشت، `GOMROK_IMAGE_TAG` را به نسخهٔ قبلی برگردانید و backup پیش از ارتقا را بازیابی کنید.

4. Migration و log را بررسی کنید.
5. login نقش‌ها، ثبت پرونده آزمایشی، هزینه، پیوست، ارسال ZIP و دریافت حسابداری را کنترل کنید (هم در سیستم اصلی و هم در یک سیستم فرعی).
6. بعد از تأیید، نسخه را به production منتقل کنید.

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
