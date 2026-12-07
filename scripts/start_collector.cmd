@echo off
setlocal
title Market Pulse Zerodha Collector
call "%~dp0python.cmd"
"%PY%" -I "%~dp0..\src\market_pulse\connectors\kite\collector.py" %*
echo.
pause