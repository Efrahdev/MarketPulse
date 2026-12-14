@echo off
rem Forward Atlas offline view control (default off). Usage: atlas_view_control enable --view-root X --pin Y ^| disable ^| status
setlocal
call "%~dp0python.cmd"
"%PY%" -B "%~dp0atlas_view_control.py" %*
