@echo off
REM Runs the central API on THIS PC so phones on the same Wi-Fi can log in.
REM DEV/LAN use only: uses the development admin account from start_dev_windows.bat.
setlocal EnableExtensions DisableDelayedExpansion
set "PROJECT_DIR=%~dp0.."
cd /d "%PROJECT_DIR%" || exit /b 1
where python >nul 2>nul || (echo Python 3.11+ is required.& pause & exit /b 1)
if not exist backend\desktop_entry.py (echo [ERROR] backend folder not found.& pause & exit /b 1)
if not exist backend\.venv python -m venv backend\.venv
call backend\.venv\Scripts\activate.bat
python -m pip install -r backend\requirements.txt
if errorlevel 1 (echo [ERROR] pip install failed.& pause & exit /b 1)
echo.
echo Your PC addresses - use the Wi-Fi IPv4 one on the phone, port 8000:
ipconfig | findstr /i "IPv4"
echo.
echo Phone login address example:  192.168.1.10:8000
echo Allow Python through Windows Firewall, Private network, when asked.
echo Dev login: admin / admin   change it for real use
echo.
cd /d "%PROJECT_DIR%\backend"
set ENVIRONMENT=development
set DATABASE_URL=sqlite:///./dev_gomrok.sqlite3
set UPLOAD_DIR=./var/documents
set JWT_SECRET_KEY=DEV_ONLY_SECRET_KEY_CHANGE_BEFORE_DEPLOYMENT_123456
REM The Android app runs from https://localhost (Capacitor); the backend rejects unlisted origins.
REM null is the origin of the Windows desktop app (file://) when it talks to this server.
set CORS_ORIGINS=https://localhost,http://localhost,http://localhost:5173,http://127.0.0.1:5173,null
set BOOTSTRAP_ADMIN_USERNAME=admin
set BOOTSTRAP_ADMIN_PASSWORD=admin
uvicorn app.main:app --host 0.0.0.0 --port 8000
pause
