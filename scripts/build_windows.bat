@echo off
REM Delayed expansion is deliberately OFF (it would be inherited from the caller otherwise).
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0.."
if not exist build-logs mkdir build-logs
echo [STAGE] Windows preflight: required tools
where python >nul 2>nul || (echo [ERROR] Python 3.11+ is required.& exit /b 1)
where node >nul 2>nul || (echo [ERROR] Node.js 20+ is required.& exit /b 1)
where npm >nul 2>nul || (echo [ERROR] npm is required.& exit /b 1)
python --version
node --version
call npm --version

echo [STAGE] Python virtual environment
if not exist backend\.venv python -m venv backend\.venv
if errorlevel 1 (echo [ERROR] Could not create the Python virtual environment.& exit /b 1)
call backend\.venv\Scripts\activate.bat
if errorlevel 1 (echo [ERROR] Could not activate the Python virtual environment.& exit /b 1)

echo [STAGE] Python dependencies
python -m pip install --upgrade pip
if errorlevel 1 (echo [ERROR] pip upgrade failed.& exit /b 1)
python -m pip install -r backend\requirements.txt pyinstaller
if errorlevel 1 (echo [ERROR] pip install failed.& exit /b 1)

echo [STAGE] Python source compilation
python -m compileall -q backend\app backend\desktop_entry.py
if errorlevel 1 exit /b 1

echo [STAGE] PyInstaller API packaging
if exist backend\build rmdir /s /q backend\build
if exist backend\dist rmdir /s /q backend\dist
python -m PyInstaller --noconfirm --clean --onedir --distpath backend\dist --workpath backend\build --specpath backend --name gomrok-backend --paths backend --hidden-import app.main --collect-submodules app --collect-all fastapi --collect-all starlette --collect-all uvicorn --collect-all pydantic --collect-all pydantic_core --collect-all pydantic_settings --collect-all sqlalchemy --collect-all argon2 --collect-all jwt --collect-all openpyxl --collect-all multipart --collect-all email_validator --collect-all psycopg --collect-all tzdata --collect-all reportlab --collect-all bidi --collect-all arabic_reshaper --collect-all PIL --add-data "backend\app\assets;app\assets" backend\desktop_entry.py
if errorlevel 1 exit /b 1

echo [STAGE] Verify bundled API
node scripts\verify_windows_backend.cjs backend\dist\gomrok-backend
if errorlevel 1 exit /b 1
cd /d "%~dp0..\frontend"

echo [STAGE] Frontend dependencies
call npm install
if errorlevel 1 exit /b 1

echo [STAGE] Frontend web build
call npm run build
if errorlevel 1 exit /b 1

echo [STAGE] Electron installer packaging
set CSC_IDENTITY_AUTO_DISCOVERY=false
rem Keep the extracted winCodeSign cache: extracting it again needs admin rights (the archive has macOS symlinks).
rem Remove only old archive files if any are left.
if exist "%LOCALAPPDATA%\electron-builder\Cache\winCodeSign" del /q "%LOCALAPPDATA%\electron-builder\Cache\winCodeSign\*.7z" >nul 2>nul
if exist release rmdir /s /q release
if exist release (echo [ERROR] Could not remove old Windows output. Close the app and retry.& exit /b 1)
rem A real signing certificate comes from the Azure settings in the environment.
if defined GOMROK_PUBLISHER_NAME (call npm run electron:dist:azure) else (call npm run electron:dist)
if errorlevel 1 exit /b 1

echo [STAGE] Verify packaged API and installer
node ..\scripts\verify_windows_backend.cjs release\win-unpacked\resources\backend
if errorlevel 1 exit /b 1
node ..\scripts\verify_windows_installer.cjs release
if errorlevel 1 exit /b 1
echo Windows installer created under frontend\release.
echo The installer bundles the local API and SQLite database. Runtime data is stored in the user's AppData folder.
exit /b 0
