@echo off
setlocal
set "PROJECT_DIR=%~dp0.."
cd /d "%PROJECT_DIR%"
where python >nul 2>nul || (echo Python 3.11+ is required.& exit /b 1)
where node >nul 2>nul || (echo Node.js 20+ is required.& exit /b 1)
if not exist backend\.venv python -m venv backend\.venv
call backend\.venv\Scripts\activate.bat
pip install -r backend\requirements.txt
start "Gomrok API" cmd /k "cd /d ""%PROJECT_DIR%\backend"" ^& set ENVIRONMENT=development ^& set DATABASE_URL=sqlite:///./dev_gomrok.sqlite3 ^& set UPLOAD_DIR=./var/documents ^& set JWT_SECRET_KEY=DEV_ONLY_SECRET_KEY_CHANGE_BEFORE_DEPLOYMENT_123456 ^& set BOOTSTRAP_ADMIN_USERNAME=admin ^& set BOOTSTRAP_ADMIN_PASSWORD=admin ^& uvicorn app.main:app --reload --host 127.0.0.1 --port 8000"
cd /d "%PROJECT_DIR%\frontend"
if not exist node_modules npm install
npm run dev -- --host 127.0.0.1
