rem Shared by the launchers: use the project environment when it exists.
set "PY=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=C:\Users\ayaan\AppData\Local\Programs\Python\Python314\python.exe"
