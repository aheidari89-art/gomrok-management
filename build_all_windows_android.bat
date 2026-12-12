@echo off
REM ============================================================
REM  Gomrok Management - combined builder (Windows EXE + Android debug APK)
REM  Usage:  build_all_windows_android.bat            -> EXE + APK
REM          build_all_windows_android.bat android    -> APK only
REM          build_all_windows_android.bat windows    -> EXE only
REM ============================================================
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
set "ROOT=%CD%"
set "LOGDIR=%ROOT%\build-logs"
set "OUTDIR=%ROOT%\dist"
if not exist "%LOGDIR%" mkdir "%LOGDIR%"
if not exist "%OUTDIR%" mkdir "%OUTDIR%"

set "LOG=%LOGDIR%\build-all.log"
set "WINLOG=%LOGDIR%\windows-build.log"
set "APKLOG=%LOGDIR%\android-build.log"
set "GENERAL_REPORT=%LOGDIR%\build-failure-report.txt"
set "WIN_REPORT=%LOGDIR%\windows-failure-report.txt"
set "APK_REPORT=%LOGDIR%\android-failure-report.txt"
if exist "%GENERAL_REPORT%" del /q "%GENERAL_REPORT%"
if exist "%WIN_REPORT%" del /q "%WIN_REPORT%"
if exist "%APK_REPORT%" del /q "%APK_REPORT%"

>"%LOG%" echo Gomrok Management combined build started %DATE% %TIME%
>"%WINLOG%" echo Windows build started %DATE% %TIME%
>"%APKLOG%" echo Android build started %DATE% %TIME%
>>"%LOG%" echo Project=%ROOT%

set "DO_WIN=1"
set "DO_APK=1"
set "WIN_STATUS=SKIPPED"
set "APK_STATUS=SKIPPED"
if /i "%~1"=="android" set "DO_WIN=0"
if /i "%~1"=="windows" set "DO_APK=0"
set "FAIL_PLATFORM=General"
set "FAIL_STAGE=Project path and required files"
set "FAIL_LOG=%LOG%"
set "FAIL_REPORT=%GENERAL_REPORT%"

echo ============================================================
echo       GOMROK MANAGEMENT - WINDOWS + ANDROID BUILDER
echo ============================================================
echo Project: %ROOT%
echo Main log: %LOG%
echo.

REM ---- 0. Project path must be plain ASCII (Gradle/AAPT2 break on Persian letters in the path) ----
powershell -NoProfile -ExecutionPolicy Bypass -Command "if ($env:ROOT -cmatch '[^\u0000-\u007F]') { exit 1 } else { exit 0 }"
if errorlevel 1 (
  echo [ERROR] The project path contains non-English characters:
  echo         !ROOT!
  echo [ERROR] Move the whole folder to a simple path like C:\GomrokManagement and run this file again.
  >>"%LOG%" echo NON_ASCII_PATH=!ROOT!
  >>"%LOG%" echo [STAGE] Project path validation
  goto :fail
)

if not exist "backend\desktop_entry.py" (echo [ERROR] Project root not detected. Keep this BAT beside backend, frontend and scripts.& >>"%LOG%" echo [STAGE] Required project files& goto :fail)
if not exist "scripts\build_windows.bat" (echo [ERROR] scripts\build_windows.bat not found.& >>"%LOG%" echo [STAGE] Required project files& goto :fail)
if not exist "scripts\build_android_debug.bat" (echo [ERROR] scripts\build_android_debug.bat not found.& >>"%LOG%" echo [STAGE] Required project files& goto :fail)
if not exist "scripts\write_build_report.cjs" (echo [ERROR] scripts\write_build_report.cjs not found.& pause& exit /b 1)

REM ---- 1. Tool checks. Standalone builds never require the other platform's tools. ----
set "FAIL_STAGE=Node.js and npm preflight"
where node >nul 2>nul || (echo [ERROR] Node.js not found. Install Node.js 20 or newer.& goto :fail)
where npm >nul 2>nul || (echo [ERROR] npm not found. Reinstall Node.js with npm.& goto :fail)
node -e "process.exit(Number(process.versions.node.split('.')[0]) >= 20 ? 0 : 1)" || (echo [ERROR] Node.js 20 or newer is required.& goto :fail)

if "%DO_WIN%"=="1" (
  set "FAIL_PLATFORM=Windows"
  set "FAIL_STAGE=Python preflight"
  set "FAIL_REPORT=%WIN_REPORT%"
  where python >nul 2>nul || (echo [ERROR] Python not found. Install Python 3.11 or newer.& goto :fail)
  python -c "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" || (echo [ERROR] Python 3.11 or newer is required.& goto :fail)
)

if "%DO_APK%"=="1" (
  set "FAIL_PLATFORM=Android"
  set "FAIL_STAGE=Android JDK and SDK preflight"
  set "FAIL_REPORT=%APK_REPORT%"
  call :check_android_tools
  if errorlevel 1 goto :fail
)

REM ---- 2. Versions into the log. npm is a .cmd file: it MUST be started with CALL. ----
>>"%LOG%" echo Node:
node --version >>"%LOG%" 2>&1
>>"%LOG%" echo npm:
call npm --version >>"%LOG%" 2>&1
if "%DO_WIN%"=="1" (
  >>"%LOG%" echo Python:
  python --version >>"%LOG%" 2>&1
)
if "%DO_APK%"=="1" (
  >>"%LOG%" echo Java:
  java -version >>"%LOG%" 2>&1
  >>"%LOG%" echo Java compiler:
  javac -version >>"%LOG%" 2>&1
  >>"%LOG%" echo JAVA_HOME=!JAVA_HOME!
  >>"%LOG%" echo AndroidSDK=!ANDROID_SDK_ROOT!
)
echo Preflight checks passed.
echo.

REM ---- 3. API URL for the APK only ----
if "%DO_APK%"=="1" (
  set "FAIL_PLATFORM=Android"
  set "FAIL_STAGE=Android API URL"
  set "FAIL_REPORT=%APK_REPORT%"
  call :ask_api_url
  if errorlevel 1 goto :fail
)

REM ---- 4. Builds are independent: a failed EXE does not stop the APK. ----
if "%DO_WIN%"=="1" call :build_windows
if "%DO_APK%"=="1" call :build_android

echo.
echo ============================================================
echo  RESULT
echo ============================================================
echo Windows EXE : !WIN_STATUS!
echo Android APK : !APK_STATUS!
>>"%LOG%" echo RESULT Windows=!WIN_STATUS! Android=!APK_STATUS!
if "!WIN_STATUS!"=="OK" echo   Windows installer: %OUTDIR%\Gomrok-Management-Windows-Setup.exe
if "!APK_STATUS!"=="OK" echo   Android APK: %OUTDIR%\Gomrok-Management-Android-debug.apk
if "!WIN_STATUS!"=="FAILED" echo   Windows failure report: %WIN_REPORT%
if "!APK_STATUS!"=="FAILED" echo   Android failure report: %APK_REPORT%
echo Main log: %LOG%
echo Windows detail log: %WINLOG%
echo Android detail log: %APKLOG%
echo.
echo IMPORTANT: Android output is DEBUG-signed for testing, not a Play Store release.
set "EXITCODE=0"
if "!WIN_STATUS!"=="FAILED" set "EXITCODE=1"
if "!APK_STATUS!"=="FAILED" set "EXITCODE=1"
pause
exit /b !EXITCODE!

REM ============================================================
:check_android_tools
where java >nul 2>nul || (echo [ERROR] Java not found. Install JDK 17.& exit /b 1)
where javac >nul 2>nul || (echo [ERROR] javac not found. A JRE alone is not enough; install a full JDK 17.& exit /b 1)
set "JAVA_VERSION="
for /f "tokens=3" %%V in ('java -version 2^>^&1 ^| findstr /i "version"') do if not defined JAVA_VERSION set "JAVA_VERSION=%%~V"
if not defined JAVA_VERSION (echo [ERROR] Could not read Java version.& exit /b 1)
for /f "tokens=1 delims=." %%M in ("!JAVA_VERSION!") do set "JAVA_MAJOR=%%M"
if not "!JAVA_MAJOR!"=="17" (
  echo [ERROR] This build requires Java 17. Detected Java !JAVA_VERSION!.
  echo [ERROR] Fix JAVA_HOME and PATH so java and javac both point to JDK 17.
  exit /b 1
)
REM Gradle prefers JAVA_HOME over PATH, so JAVA_HOME must also be JDK 17.
if defined JAVA_HOME (
  if not exist "!JAVA_HOME!\bin\javac.exe" (
    echo [ERROR] JAVA_HOME is set but javac.exe is missing there: !JAVA_HOME!
    echo [ERROR] Point JAVA_HOME to your JDK 17 folder or remove the variable.
    exit /b 1
  )
  "!JAVA_HOME!\bin\javac.exe" -version 2>&1 | findstr /b /c:"javac 17" >nul
  if errorlevel 1 (
    echo [ERROR] JAVA_HOME does not point to JDK 17: !JAVA_HOME!
    exit /b 1
  )
)
if not defined ANDROID_SDK_ROOT if defined ANDROID_HOME set "ANDROID_SDK_ROOT=!ANDROID_HOME!"
if not defined ANDROID_SDK_ROOT if exist "%LOCALAPPDATA%\Android\Sdk" set "ANDROID_SDK_ROOT=%LOCALAPPDATA%\Android\Sdk"
if not defined ANDROID_HOME if defined ANDROID_SDK_ROOT set "ANDROID_HOME=!ANDROID_SDK_ROOT!"
if not defined ANDROID_SDK_ROOT (echo [ERROR] Android SDK not found. Install it through Android Studio SDK Manager.& exit /b 1)
if not exist "!ANDROID_SDK_ROOT!\platform-tools" (echo [ERROR] Android SDK platform-tools missing in !ANDROID_SDK_ROOT!& exit /b 1)
if not exist "!ANDROID_SDK_ROOT!\platforms" (echo [ERROR] Android SDK platforms folder missing. Install an Android SDK Platform.& exit /b 1)
set "PATH=!ANDROID_SDK_ROOT!\platform-tools;!PATH!"
echo Java !JAVA_VERSION! and Android SDK found.
exit /b 0

REM ============================================================
:ask_api_url
if not defined VITE_API_BASE_URL (
  echo Enter the central API URL embedded into the Android APK.
  echo Prefer HTTPS. For trusted local Wi-Fi only, use your computer's LAN IP.
  echo Do NOT use 127.0.0.1 or localhost - on a phone that means the phone itself.
  echo Example: https://server.example/api
  echo Example LAN: http://192.168.1.10:8000/api
  echo No server yet? Just press Enter: the address can be typed on the app login screen later.
  set /p "VITE_API_BASE_URL=Central API URL (press Enter to set it later in the app): "
)
if not defined VITE_API_BASE_URL (
  echo No server address given: using a placeholder. The real address can be entered later on the app login screen.
  set "VITE_API_BASE_URL=http://192.168.1.10:8000/api"
)
echo !VITE_API_BASE_URL!| findstr /b /i /r "https*://" >nul
if errorlevel 1 (echo [ERROR] The API URL must start with http:// or https://& set "VITE_API_BASE_URL="& exit /b 1)
echo !VITE_API_BASE_URL!| findstr /i "localhost 127.0.0.1" >nul
if not errorlevel 1 (echo [ERROR] localhost / 127.0.0.1 cannot work from a phone. Use the server address or LAN IP.& set "VITE_API_BASE_URL="& exit /b 1)
>>"%LOG%" echo AndroidAPI=!VITE_API_BASE_URL!
exit /b 0

REM ============================================================
:build_windows
set "WIN_STATUS=FAILED"
echo [Windows] Building installer EXE. This can take 10-20 minutes; output goes to the log file...
>>"%LOG%" echo [Windows] build started %DATE% %TIME%
call "%ROOT%\scripts\build_windows.bat" >"%WINLOG%" 2>&1
set "BUILD_RC=!ERRORLEVEL!"
type "%WINLOG%" >>"%LOG%"
if not "!BUILD_RC!"=="0" (
  echo [ERROR] Windows build failed with exit code !BUILD_RC!.
  call :report_windows_failure !BUILD_RC!
  exit /b 1
)
>>"%WINLOG%" echo [STAGE] Locate Windows installer
set "EXE="
for %%F in ("%ROOT%\frontend\release\*Setup.exe") do set "EXE=%%~fF"
if not defined EXE (
  >>"%WINLOG%" echo [ERROR] Windows build reported success but no Setup.exe was found.
  call :report_windows_failure 1
  exit /b 1
)
>>"%WINLOG%" echo [STAGE] Copy Windows installer to dist
copy /y "!EXE!" "%OUTDIR%\Gomrok-Management-Windows-Setup.exe" >nul
if errorlevel 1 (
  >>"%WINLOG%" echo [ERROR] Could not copy the Windows installer to %OUTDIR%.
  call :report_windows_failure 1
  exit /b 1
)
if exist "%WIN_REPORT%" del /q "%WIN_REPORT%"
set "WIN_STATUS=OK"
echo [Windows] Done: %OUTDIR%\Gomrok-Management-Windows-Setup.exe
exit /b 0

:report_windows_failure
node "%ROOT%\scripts\write_build_report.cjs" --platform Windows --stage "Windows build" --exit-code "%~1" --log "%WINLOG%" --report "%WIN_REPORT%" --summary "%LOG%"
if errorlevel 1 echo [ERROR] Could not create the Windows failure report. See %WINLOG%.
exit /b 0

REM ============================================================
:build_android
set "APK_STATUS=FAILED"
echo [Android] Building debug APK. First run downloads Gradle and SDK parts and can take 10-30 minutes; output goes to the log file...
>>"%LOG%" echo [Android] build started %DATE% %TIME%
call "%ROOT%\scripts\build_android_debug.bat" >"%APKLOG%" 2>&1
set "BUILD_RC=!ERRORLEVEL!"
type "%APKLOG%" >>"%LOG%"
if not "!BUILD_RC!"=="0" (
  echo [ERROR] Android build failed with exit code !BUILD_RC!.
  call :report_android_failure !BUILD_RC!
  exit /b 1
)
>>"%APKLOG%" echo [STAGE] Locate and verify APK
set "APK=%ROOT%\frontend\android\app\build\outputs\apk\debug\app-debug.apk"
if not exist "!APK!" (
  >>"%APKLOG%" echo [ERROR] APK build reported success but the APK was not found.
  call :report_android_failure 1
  exit /b 1
)
for %%F in ("!APK!") do if %%~zF LEQ 0 (
  >>"%APKLOG%" echo [ERROR] APK is empty.
  call :report_android_failure 1
  exit /b 1
)
>>"%APKLOG%" echo [STAGE] Copy Android APK to dist
copy /y "!APK!" "%OUTDIR%\Gomrok-Management-Android-debug.apk" >nul
if errorlevel 1 (
  >>"%APKLOG%" echo [ERROR] Could not copy the APK to %OUTDIR%.
  call :report_android_failure 1
  exit /b 1
)
if exist "%APK_REPORT%" del /q "%APK_REPORT%"
set "APK_STATUS=OK"
echo [Android] Done: %OUTDIR%\Gomrok-Management-Android-debug.apk
exit /b 0

:report_android_failure
node "%ROOT%\scripts\write_build_report.cjs" --platform Android --stage "Android build" --exit-code "%~1" --log "%APKLOG%" --report "%APK_REPORT%" --summary "%LOG%"
if errorlevel 1 echo [ERROR] Could not create the Android failure report. See %APKLOG%.
exit /b 0

REM ============================================================
:fail
>>"%LOG%" echo BUILD_FAILED=%DATE% %TIME% platform=!FAIL_PLATFORM! stage=!FAIL_STAGE!
where node >nul 2>nul
if errorlevel 1 (
  >"!FAIL_REPORT!" echo Gomrok Management build failure report
  >>"!FAIL_REPORT!" echo Platform: !FAIL_PLATFORM!
  >>"!FAIL_REPORT!" echo Failed stage: !FAIL_STAGE!
  >>"!FAIL_REPORT!" echo Suggested remedy: Install Node.js 20 or newer, then rerun the standalone build.
  >>"!FAIL_REPORT!" echo Full log: !FAIL_LOG!
  type "!FAIL_REPORT!"
) else (
  node "%ROOT%\scripts\write_build_report.cjs" --platform "!FAIL_PLATFORM!" --stage "!FAIL_STAGE!" --exit-code 1 --log "!FAIL_LOG!" --report "!FAIL_REPORT!" --summary "%LOG%"
)
echo.
echo Build stopped at: !FAIL_STAGE!
echo Failure report: !FAIL_REPORT!
echo Full log: !FAIL_LOG!
pause
exit /b 1
