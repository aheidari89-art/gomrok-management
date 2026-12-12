@echo off
REM Builds the RELEASE-signed Android APK (output: dist\Gomrok-Management-Android-release.apk).
REM Needs Git Bash (it comes with Git for Windows), JDK 17, Android SDK and Node.
REM Set GOMROK_KEYSTORE_PATH, GOMROK_KEYSTORE_PASSWORD, GOMROK_KEY_ALIAS and GOMROK_KEY_PASSWORD,
REM or let the script ask for the keystore password.
bash "%~dp0build_android_release.sh"
exit /b %ERRORLEVEL%
