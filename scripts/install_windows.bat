@echo off
setlocal
cd /d "%~dp0.."
echo === Gomrok Management - Windows prerequisites ===
where docker >nul 2>nul
if errorlevel 1 echo Docker Desktop is not installed. Install Docker Desktop for PostgreSQL and Compose.
where node >nul 2>nul
if errorlevel 1 echo Node.js 20+ is required to build the PWA.
where python >nul 2>nul
if errorlevel 1 echo Python 3.11+ is required for local backend development.
if not exist .env copy .env.example .env
echo.
echo Edit .env and replace all secrets before starting.
echo For production deployment, configure TLS files under deployment\certs\fullchain.pem and privkey.pem.
pause
