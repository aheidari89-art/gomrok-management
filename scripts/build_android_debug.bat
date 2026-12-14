@echo off
REM Builds the Android DEBUG APK. Safe to run alone or from build_all_windows_android.bat.
REM NOTE: delayed expansion is deliberately OFF (it is inherited from the caller otherwise).
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0..\frontend" || (echo [ERROR] frontend folder not found.& exit /b 1)

echo [STAGE] Android preflight: Node, JDK and SDK
where node >nul 2>nul || (echo [ERROR] Node.js 20+ is required.& exit /b 1)
where npm >nul 2>nul || (echo [ERROR] npm is required.& exit /b 1)
where java >nul 2>nul || (echo [ERROR] JDK 17 is required.& exit /b 1)

REM ---- Android SDK location (Gradle needs it) ----
if not defined ANDROID_SDK_ROOT if defined ANDROID_HOME set "ANDROID_SDK_ROOT=%ANDROID_HOME%"
if not defined ANDROID_SDK_ROOT if exist "%LOCALAPPDATA%\Android\Sdk" set "ANDROID_SDK_ROOT=%LOCALAPPDATA%\Android\Sdk"
if not defined ANDROID_SDK_ROOT (echo [ERROR] Android SDK not found. Install it with Android Studio SDK Manager.& exit /b 1)
if not defined ANDROID_HOME set "ANDROID_HOME=%ANDROID_SDK_ROOT%"

echo [STAGE] Android API URL
if not defined VITE_API_BASE_URL set /p "VITE_API_BASE_URL=Central API URL (press Enter to set it later in the app): "
if not defined VITE_API_BASE_URL (
  echo No server address given: using a placeholder. Enter the real address later on the app login screen.
  set "VITE_API_BASE_URL=http://192.168.1.10:8000/api"
)
echo %VITE_API_BASE_URL%| findstr /i "localhost 127.0.0.1" >nul
if not errorlevel 1 (echo [ERROR] localhost / 127.0.0.1 cannot work from a phone. Use the server address or LAN IP.& exit /b 1)
set "CLEARTEXT=false"
if /i "%VITE_API_BASE_URL:~0,7%"=="http://" set "CLEARTEXT=true"
echo API URL: %VITE_API_BASE_URL%
echo Cleartext HTTP allowed in APK: %CLEARTEXT%

echo [STAGE] Frontend dependencies
if not exist node_modules (
  call npm install
  if errorlevel 1 (echo [ERROR] npm install failed.& exit /b 1)
)
REM Capacitor asks an interactive telemetry question on first run; that would hang when output is logged.
call npx cap telemetry off >nul 2>&1

echo [STAGE] Frontend web build
call npm run build
if errorlevel 1 (echo [ERROR] Web build failed - see the messages above.& exit /b 1)

echo [STAGE] Capacitor Android project creation
if not exist android (
  call npx cap add android
  if errorlevel 1 (echo [ERROR] cap add android failed.& exit /b 1)
)

echo [STAGE] Capacitor sync
call npx cap sync android
if errorlevel 1 (echo [ERROR] cap sync failed.& exit /b 1)

echo [STAGE] Android network policy
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0configure_android.ps1" -Manifest "android\app\src\main\AndroidManifest.xml" -Cleartext %CLEARTEXT%
if errorlevel 1 (echo [ERROR] Could not configure Android network policy.& exit /b 1)
if not exist android\gradlew.bat (echo [ERROR] Android Gradle wrapper not found.& exit /b 1)
REM cap sync writes the mixed-content flag. Check it, because an APK that blocks HTTP
REM shows "server not reachable" on the phone and looks like a network fault.
if /i "%CLEARTEXT%"=="true" (
  findstr /c:"\"allowMixedContent\": true" "android\app\src\main\assets\capacitor.config.json" >nul
  if errorlevel 1 (echo [ERROR] capacitor.config.json blocks HTTP. Check that VITE_API_BASE_URL is set before cap sync.& exit /b 1)
)

echo [STAGE] Android SDK licenses
REM Best effort: accept SDK licenses so Gradle can auto-install missing platform/build-tools.
set "SDKM=%ANDROID_SDK_ROOT%\cmdline-tools\latest\bin\sdkmanager.bat"
if exist "%SDKM%" (
  echo Accepting Android SDK licenses...
  (for /l %%i in (1,1,80) do @echo y) | "%SDKM%" --licenses >nul 2>&1
)

echo [STAGE] Gradle assembleDebug
REM Use the full path: some shells do not look for gradlew.bat in the current folder.
set "ANDROID_DIR=%~dp0..\frontend\android"
call "%ANDROID_DIR%\gradlew.bat" -p "%ANDROID_DIR%" assembleDebug
set "GRADLE_RC=%ERRORLEVEL%"
if not "%GRADLE_RC%"=="0" (echo [ERROR] Gradle failed with exit code %GRADLE_RC%.& exit /b %GRADLE_RC%)

echo [STAGE] Verify APK artifact
if not exist android\app\build\outputs\apk\debug\app-debug.apk (echo [ERROR] APK artifact not found.& exit /b 1)
echo Debug APK: frontend\android\app\build\outputs\apk\debug\app-debug.apk
exit /b 0
