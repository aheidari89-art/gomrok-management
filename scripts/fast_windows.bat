@echo off
REM Fast update of the runnable app folder. No installer.
REM Usage: fast_windows.bat            (rebuild only what changed)
REM        fast_windows.bat --backend  (force backend rebuild)
REM        fast_windows.bat --all      (rebuild web files and backend)
setlocal EnableExtensions
cd /d "%~dp0.."
node scripts\fast_windows.cjs %*
if errorlevel 1 (
  echo [FAILED] Update failed. Read the message above.
  exit /b 1
)
echo [OK] Run: frontend\release\win-unpacked\Gomrok Management.exe
exit /b 0
