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
title Market Pulse - Control Centre
rem Opens the Control Centre: every part with its own controls and its real health.
"%PY%" -I "scripts\control.py" centre
if errorlevel 1 (
  pause
  exit /b 1
)
timeout /t 4 >nul
