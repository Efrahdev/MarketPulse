@echo off
setlocal
title Market Pulse Zerodha - Starting
rem One-click launcher. Double-click to start the whole app.
rem Builds on scripts\setup_environment.cmd and scripts\start_session.cmd (both unchanged).
rem scripts\startup_history_check.py is a new read-only helper.
rem Any extra options are passed to the session, e.g. --offline or --symbols NIFTY SBIN.
cd /d "%~dp0"

rem Step 1: first run only - create the private Python environment and install packages.
if not exist ".venv\Scripts\python.exe" (
  echo First run: setting up the Python environment. This can take a few minutes...
  call "scripts\setup_environment.cmd"
  if not exist ".venv\Scripts\python.exe" (
    echo.
    echo Setup did not finish, so the app cannot start. Read the message above.
    pause
    exit /b 1
  )
)

rem Step 2: stop early if another copy is already running (it owns the DuckDB database).
rem scripts\build_check.py asks the running copy which build it is and compares it with the
rem files on disk. It only reports; it never stops the running copy.
call "scripts\python.cmd"
netstat -ano | findstr /R /C:":8766 .*LISTENING" >nul 2>nul
if not errorlevel 1 (
  "%PY%" -I "scripts\build_check.py"
  if errorlevel 3 (
    echo.
    echo Another program is using port 8766, so Market Pulse cannot start. Close it and try again.
    pause
    exit /b 1
  )
  if errorlevel 2 (
    echo.
    echo To switch to the latest code: click the Market Pulse console window and press Ctrl+C.
    echo It saves its candles first. Press Ctrl+C again when it says live collection ended,
    echo answer Y if Windows asks to terminate the batch job, then double-click this launcher again.
    echo Kite history refills any minutes missed during the switch.
    echo.
    echo Press any key to open the copy that is running now anyway, or close this window.
    pause >nul
  )
  start "" "http://127.0.0.1:8766/"
  timeout /t 5 >nul
  exit /b 0
)

rem Step 3: due-diligence check of stored one-minute history (read-only, never blocks start-up).
rem The real catch-up for any missed minutes runs automatically after Kite sign-in.
call "scripts\python.cmd"
"%PY%" -I "scripts\startup_history_check.py"
echo.

rem Step 4: start the integrated session (collector, Kite backfill, dashboard).
rem It asks for your Kite sign-in and opens the dashboard in your browser.
echo Starting Market Pulse Zerodha...
call "scripts\start_session.cmd" %*
