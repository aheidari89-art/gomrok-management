# بسته‌بندی نسخه دسکتاپ و اندروید

## Windows EXE

اسکریپت `scripts/build_windows.bat` روی Windows 10/11 و با Python 3.11+، Node.js 22+ و npm اجرا می‌شود. این اسکریپت:

1. وابستگی‌های بک‌اند را در محیط مجازی نصب می‌کند.
2. API محلی FastAPI را با PyInstaller در `backend/dist/gomrok-backend` بسته‌بندی و وجود فایل EXE و پوشه `_internal` را بررسی می‌کند.
3. React/Vite را build می‌کند (نشانی پیش‌فرض سرور `http://localhost:8000/api` است و در صفحه ورود قابل تغییر است).
4. خروجی قدیمی Electron را پاک می‌کند، نصب‌کننده NSIS را می‌سازد و وجود سرویس در `frontend/release/win-unpacked/resources/backend` را بررسی می‌کند.

برنامه ویندوز به‌طور پیش‌فرض چندکاربره است و مثل گوشی به سرور مرکزی (`http://localhost:8000/api`) وصل می‌شود؛ هیچ سرویس یا پایگاه داده محلی اجرا نمی‌کند. سرویس همراه برنامه (فقط روی loopback در `127.0.0.1:8765`) و پایگاه داده SQLite در پوشه اختصاصی کاربر (`AppData`) فقط در حالت تک‌کاربره (`GOMROK_EDITION=single`) استفاده می‌شوند. نام کاربری و رمز مدیر اولیه `admin` / `admin` است؛ بعد از اولین ورود رمز را تغییر دهید.

برای ساخت مستقل ویندوز، `build_windows_only.bat` را اجرا کنید؛ خروجی نسخه‌دار در `frontend/release/Gomrok-Management-0.3.7-Setup.exe` و نسخه با نام ثابت در `dist/Gomrok-Management-Windows-Setup.exe` قرار می‌گیرد. هنگام شکست، `build-logs/windows-failure-report.txt` مرحله ناموفق، راهکار و مسیر لاگ کامل را نشان می‌دهد.

## Android APK

برای ساخت مستقل اندروید، `build_android_only.bat` را اجرا کنید. این مسیر به Node.js 22، JDK 21، Android SDK و ابزارهای Gradle نیاز دارد و Python را بررسی نمی‌کند. نشانی API مرکزی را وارد کنید. برای ورود اولیه و تأیید نهایی، گوشی باید به API مرکزی قابل دسترس وصل شود؛ ثبت محلی و ساخت بسته روزانه در حالت آفلاین باقی می‌ماند. گزارش شکست در `build-logs/android-failure-report.txt` و لاگ کامل در `build-logs/android-build.log` ذخیره می‌شود.

خروجی debug: `frontend/android/app/build/outputs/apk/debug/app-debug.apk`.

این اسکریپت APK امضاشده انتشار عمومی تولید نمی‌کند. برای انتشار باید keystore سازمانی ایجاد و تنظیمات signing جداگانه انجام شود.

## انتقال Wi-Fi

در این نسخه انتقال دستی فایل رمزگذاری‌شده `.gtruck` مسیر عملیاتی موجود است. اتصال خودکار گوشی به Inbox رایانه از طریق Wi-Fi هنوز پیاده‌سازی نشده است؛ صرف قرار داشتن دو دستگاه روی یک شبکه به معنی انتقال خودکار نیست. این قابلیت نیازمند سرویس دریافت شبکه، احراز هویت دستگاه، صف Inbox، رسید دریافت، کنترل تکرار و UI پذیرش در رایانه است.

## آزمون نهایی

برای خطای «فایل سرویس داخلی پیدا نشد»، نسخه اصلاح‌شده را در پوشه جدید باز کنید و `build_all_windows_android.bat windows` را اجرا کنید. سپس برنامه را ببندید و نصب‌کننده جدید `dist/Gomrok-Management-Windows-Setup.exe` را نصب کنید. پوشه داده‌های AppData را پاک نکنید تا اطلاعات و حساب مدیر قبلی حفظ شوند. کپی دستی تنها فایل EXE سرویس کافی نیست؛ پوشه `_internal` هم لازم است.

آزمون کنترل بسته و گزارش شکست: `node --test scripts/verify_windows_backend.test.cjs scripts/verify_windows_installer.test.cjs scripts/write_build_report.test.cjs`.

Build موفق به‌تنهایی آزمون نصب/اجرا نیست. پس از ساخت، EXE را روی Windows پاک و APK را روی گوشی واقعی نصب کنید و ورود، ثبت آفلاین، خروجی `.gtruck`، رمز اشتباه، فایل دستکاری‌شده، Import، پیش‌نمایش، اصلاح، رد، تأیید تکی و گروهی، قطع شبکه و بازیابی را اجرا و نتیجه را ثبت کنید.
