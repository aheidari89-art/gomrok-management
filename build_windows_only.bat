@echo off
REM ============================================================
REM  Gomrok Management - Windows ONLY builder
REM  Output: dist\Gomrok-Management-Windows-Setup.exe
REM  Needs Node.js 20+ and Python 3.11+; Android tools are not required.
REM  Runs the shared pipeline in scripts\build_windows.bat:
REM    backend exe (PyInstaller) -> verify -> renderer build -> electron-builder
REM ============================================================
call "%~dp0build_all_windows_android.bat" windows
exit /b %ERRORLEVEL%
