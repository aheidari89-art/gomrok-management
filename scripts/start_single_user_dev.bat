@echo off
setlocal
set "PROJECT_DIR=%~dp0.."
cd /d "%PROJECT_DIR%"
where python >nul 2>nul || (echo Python 3.11+ is required.& exit /b 1)
where node >nul 2>nul || (echo Node.js 20+ is required.& exit /b 1)
if not exist backend\.venv python -m venv backend\.venv
call backend\.venv\Scripts\activate.bat
pip install -r backend\requirements.txt
if not exist backend\var\single mkdir backend\var\single
rem Single-user edition from source: its own database file, automatic owner sign-in, no PostgreSQL.
start "Gomrok API (single-user)" cmd /k "cd /d ""%PROJECT_DIR%\backend"" ^& set ENVIRONMENT=development ^& set SINGLE_USER_MODE=true ^& set DATABASE_URL=sqlite:///./var/single/gomrok-single.sqlite3 ^& set UPLOAD_DIR=./var/single/documents ^& set EXPORT_DIR=./var/single/exports ^& set JWT_SECRET_KEY=DEV_ONLY_SECRET_KEY_CHANGE_BEFORE_DEPLOYMENT_123456 ^& set BOOTSTRAP_ADMIN_USERNAME=admin ^& set BOOTSTRAP_ADMIN_PASSWORD=admin ^& uvicorn app.main:app --reload --host 127.0.0.1 --port 8000"
cd /d "%PROJECT_DIR%\frontend"
if not exist node_modules npm install
npm run dev -- --host 127.0.0.1
