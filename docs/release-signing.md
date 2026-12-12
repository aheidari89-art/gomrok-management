# ساخت secretهای امضای Release برای GitHub

این راهنما یک بار انجام می‌شود. بعد از آن، کار CI با نام «Android release APK (optional)» در هر اجرا APK امضاشده می‌سازد.

کلید امضا و رمزهای آن را در هیچ فایل مخزن نگذارید. `.gitignore` فایل‌های `*.jks` و `*.keystore` را نگه می‌دارد، اما مسیر امن همان secretهای GitHub است.

## ۱. ساخت فایل کلید

پیش‌نیاز: JDK 17.

در Git Bash، در ریشهٔ پروژه:

```bash
"$JAVA_HOME/bin/keytool" -genkeypair -v \
  -keystore frontend/release-keystore.jks -storetype PKCS12 \
  -alias gomrok -keyalg RSA -keysize 2048 -validity 10000 \
  -dname "CN=Gomrok Management, O=Gomrok Soft, C=IR"
```

- این دستور رمز فایل کلید را می‌پرسد. یک رمز قوی بگذارید و آن را در جای امن نگه دارید.
- `-alias gomrok` نام کلید است. اگر نام دیگری گذاشتید، همان را در secret به کار ببرید.
- برای PKCS12 رمز کلید همان رمز فایل کلید است.
- اگر با `scripts\build_android_release.bat` کلید ساخته باشید، همان فایل `frontend/release-keystore.jks` است. کلید را دوباره نسازید.

**مهم:** همین کلید را برای همهٔ نسخه‌های بعدی نگه دارید. با کلید تازه، نصب نسخهٔ تازه روی نسخهٔ قبلی رد می‌شود. از فایل کلید و رمز آن نسخهٔ پشتیبان بگیرید.

## ۲. تبدیل فایل کلید به base64

GitHub مقدار secret را فقط به‌صورت متن می‌پذیرد. فایل کلید دودویی است، پس آن را به base64 تبدیل کنید.

در Git Bash:

```bash
base64 -w0 frontend/release-keystore.jks > "$TEMP/keystore.b64"
```

`-w0` یعنی هیچ خط تازه‌ای اضافه نشود. اگر خط تازه باشد، فایل کلید در CI خراب می‌شود.

در PowerShell:

```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("frontend\release-keystore.jks")) |
  Set-Content -NoNewline "$env:TEMP\keystore.b64"
```

در macOS:

```bash
base64 -i frontend/release-keystore.jks -o "$TMPDIR/keystore.b64"
```

متن فایل `keystore.b64` را کپی نکنید و در چت یا ایمیل نگذارید. جز برای secret، آن را جایی نگذارید.

## ۳. افزودن چهار secret

در GitHub: مخزن ← Settings ← Secrets and variables ← Actions ← New repository secret.

| نام secret | مقدار |
|---|---|
| `ANDROID_KEYSTORE_BASE64` | محتوای فایل `keystore.b64` |
| `ANDROID_KEYSTORE_PASSWORD` | رمز فایل کلید |
| `ANDROID_KEY_ALIAS` | نام کلید، مثل `gomrok` |
| `ANDROID_KEY_PASSWORD` | رمز کلید (برای PKCS12 همان رمز فایل کلید) |

نام‌ها باید دقیقاً همین باشند.

## ۴. افزودن secretها با GitHub CLI

اگر `gh` نصب و وارد شده است:

```bash
cd "GOMROK SOFT/GomrokManagement"
gh secret set ANDROID_KEYSTORE_BASE64 < "$TEMP/keystore.b64"
gh secret set ANDROID_KEYSTORE_PASSWORD
gh secret set ANDROID_KEY_ALIAS --body gomrok
gh secret set ANDROID_KEY_PASSWORD
```

دستورهای بدون `<` مقدار را مخفی می‌پرسند. بعد از پایان، فایل base64 را پاک کنید:

```bash
rm -f "$TEMP/keystore.b64"
```

## ۵. بررسی نتیجه

1. به تب Actions بروید و روی «CI» بزنید.
2. «Run workflow» را روی شاخهٔ `main` اجرا کنید، یا منتظر بمانید تا یک pull request merge شود (merge یک push روی `main` می‌سازد). شاخهٔ `main` محافظت شده است و push مستقیم رد می‌شود.
3. کار «Android release APK (optional)» باید سبز شود و artifact با نام `gomrok-android-release-apk` ساخته شود. پیش از نگه‌داشتن artifact، مرحلهٔ «Check the release APK version against package.json» با `aapt` بررسی می‌کند که `versionName` و `versionCode` داخل APK با `frontend/package.json` یکی باشد.
4. artifact را دانلود کنید و امضا را بررسی کنید:

```bash
"$LOCALAPPDATA/Android/Sdk/build-tools/34.0.0/apksigner.bat" verify --print-certs app-release.apk
```

باید خط `Signer #1 certificate DN` را ببینید.

اگر secretها خالی باشند، کار فقط پیام می‌دهد و بدون خطا تمام می‌شود. این رفتار عمدی است تا forkها و مخزن‌های بدون کلید نشکنند.

## ۷. گردش کار شاخه و pull request

secretها در GitHub Settings تنظیم می‌شوند و نیاز به commit ندارند. اما هر تغییر کد یا نسخه باید از شاخهٔ جدا و pull request بگذرد، چون شاخهٔ `main` محافظت شده است و push مستقیم رد می‌شود:

1. شاخهٔ تازه بسازید: `git checkout -b feature/<نام>`.
2. تغییرها را commit کنید.
3. شاخه را push کنید: `git push -u origin <نام-شاخه>`.
4. pull request باز کنید: `gh pr create --base main --head <نام-شاخه>`.
5. منتظر بمانید تا بررسی‌های الزامی سبز شوند، سپس PR را merge کنید.

## ۶. نکته‌های امنیتی

- فایل کلید و رمزها را در مدیر رمز یا گاوصندوق سازمانی نگه دارید.
- رمزها را در commit، issue، پول‌ریکوئست یا چت نگذارید.
- اگر کلید لو رفت، کلید تازه بسازید و با همان کلید تازه نسخهٔ بعدی را منتشر کنید. کاربران باید نسخهٔ قبلی را پاک کنند و نسخهٔ تازه را نصب کنند.
- هر کسی که به Settings مخزن دسترسی داشته باشد می‌تواند secretها را عوض کند. دسترسی مدیران را محدود نگه دارید.
- برای Google Play، همین کلید یا App Signing گوگل را به کار ببرید. کلید را گم نکنید؛ بازیابی آن سخت است.
