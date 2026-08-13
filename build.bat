@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pyinstaller.exe" (
  echo Please run install.bat first.
  pause
  exit /b 1
)
".venv\Scripts\pyinstaller.exe" --noconfirm --clean DeepSeekCompanion.spec
if errorlevel 1 exit /b 1
echo EXE created at dist\DeepSeekCompanionMultiProvider.exe
pause
endlocal
