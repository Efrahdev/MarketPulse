@echo off
setlocal
title Zerodha Live Check
call "%~dp0python.cmd"
"%PY%" -I "%~dp0..\src\market_pulse\connectors\kite\live_check.py" %*
echo.
pause