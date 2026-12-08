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
title Market Pulse - Stop
rem Stops everything gracefully: live minutes saved, history stopped between requests, database closed
rem cleanly, the day's backup taken after market hours. Then closes the Control Centre.
"%PY%" -I "scripts\control.py" stop
if errorlevel 1 (
  echo.
  pause
  exit /b 1
)
echo.
echo You can close this window.
timeout /t 10 >nul
