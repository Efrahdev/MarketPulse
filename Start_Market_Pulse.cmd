@echo off
rem Kept so existing shortcuts keep working: it now does exactly what "01 - START MARKET PULSE" does.
rem The console-window session (sign-in typed into the window) is still available: scripts\start_session.cmd
call "%~dp001 - START MARKET PULSE.cmd" %*
