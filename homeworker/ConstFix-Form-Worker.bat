@echo off
rem ConstFix form helper - runs CAPTCHA forms in Edge on this PC while you solve them in the Telegram Mini App.
rem First run sets itself up (about 2 minutes). After that it just starts.
setlocal
cd /d "%~dp0"
title ConstFix form helper

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (where python >nul 2>nul && python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul && set "PY=python")
if not defined PY (
  echo.
  echo Python isn't installed on this PC yet.
  echo   1. Open the Microsoft Store, search "Python 3.12", click Get.
  echo      ^(or in PowerShell:  winget install -e --id Python.Python.3.12 --scope user^)
  echo   2. Close this window and double-click ConstFix-Form-Worker.bat again.
  echo.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Setting up the helper for the first time...
  %PY% -m venv .venv || goto :fail
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :fail
)

rem Edge is used when it is installed. Only without Edge does Playwright's own browser get downloaded (once).
reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe" >nul 2>nul
if errorlevel 1 (
  if not exist ".venv\chromium.ok" (
    ".venv\Scripts\python.exe" -m playwright install chromium && echo ok> ".venv\chromium.ok"
  )
)

".venv\Scripts\python.exe" worker.py
echo.
echo The helper has stopped.
pause
exit /b 0

:fail
echo.
echo Setup didn't finish. Check the internet connection and double-click the file again.
pause
exit /b 1
