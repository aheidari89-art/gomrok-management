@echo off
REM Change the app version in one place.
REM   scripts\bump_version.bat          (patch: 0.6.2 -> 0.6.3)
REM   scripts\bump_version.bat minor
REM   scripts\bump_version.bat 1.0.0
setlocal
pushd "%~dp0.."

where node >nul 2>nul
if errorlevel 1 (
  echo Node.js is not in PATH. Install Node.js 20 or newer first.
  popd
  exit /b 1
)

if "%~1"=="" (
  node scripts\bump_version.mjs patch
) else (
  node scripts\bump_version.mjs %1
)
set "CODE=%ERRORLEVEL%"
popd
exit /b %CODE%
