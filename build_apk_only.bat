@echo off
REM Backward-compatible name for the standalone Android builder.
call "%~dp0build_android_only.bat"
exit /b %ERRORLEVEL%
