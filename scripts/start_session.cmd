@echo off
setlocal
title Market Pulse Zerodha Session
call "%~dp0python.cmd"
"%PY%" -I "%~dp0..\src\market_pulse\session.py" %*
echo.
pause
