@echo off
setlocal
cd /d "%~dp0"
rem First run only: create the private Python environment (.venv) and install the packages.
if not exist ".venv\Scripts\python.exe" (
  echo First run: setting up the Python environment. This can take a few minutes...
  call "scripts\setup_environment.cmd"
  if not exist ".venv\Scripts\python.exe" (
    echo.
    echo Setup did not finish, so Market Pulse cannot start. Read the message above.
    pause
    exit /b 1
  )
)
call "scripts\python.cmd"
title Market Pulse - Dashboard
rem Opens the dashboard. If Market Pulse is not running it starts the dashboard server first
rem (stored data; sign in to Kite in the Control Centre for live prices).
"%PY%" -I "scripts\control.py" dashboard
if errorlevel 1 (
  pause
  exit /b 1
)
timeout /t 4 >nul
