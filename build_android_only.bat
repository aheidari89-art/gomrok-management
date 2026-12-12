@echo off
REM Builds ONLY the Android debug APK (output: dist\Gomrok-Management-Android-debug.apk)
REM JDK 17, Android SDK and Node are required; Python is not checked.
call "%~dp0build_all_windows_android.bat" android
exit /b %ERRORLEVEL%
