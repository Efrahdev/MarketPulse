@echo off
setlocal
rem Create the project Python environment in .venv and install pinned packages.
cd /d "%~dp0.."
set "BASE_PY=C:\Users\ayaan\AppData\Local\Programs\Python\Python314\python.exe"
if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul && py -3.14 -m venv .venv || "%BASE_PY%" -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
  echo Python 3.14 was not found. Install it from python.org, then run this file again.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt || (echo Package installation failed. & pause & exit /b 1)
".venv\Scripts\python.exe" -m pip freeze > requirements.lock.txt
echo.
echo Environment ready. Exact versions are recorded in requirements.lock.txt.
pause
