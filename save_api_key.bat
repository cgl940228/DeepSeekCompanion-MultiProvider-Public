@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python virtual environment not found. Please run install.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" save_api_key.py
echo.
pause
endlocal
