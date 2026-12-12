@echo off
REM Run the backend and frontend test suites with one command (uses Git Bash).
bash "%~dp0test_all.sh"
exit /b %ERRORLEVEL%
