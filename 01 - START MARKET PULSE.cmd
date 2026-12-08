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
title Market Pulse - Start
rem Starts the Control Centre, the dashboard server and then every part that applies now
rem (live collector in market hours, Kite history, NSE update if behind, engine). Safe to run twice:
rem anything already running is left alone, never duplicated.
netstat -ano | findstr /R /C:":8766 .*LISTENING" >nul 2>nul
if errorlevel 1 (
  "%PY%" -I "scripts\startup_history_check.py"
  echo.
)
"%PY%" -I "scripts\control.py" start
if errorlevel 1 (
  echo.
  echo Something needs attention: the Control Centre page explains what.
  pause
  exit /b 1
)
echo.
echo This window closes by itself. Market Pulse keeps running in the background.
timeout /t 10 >nul
