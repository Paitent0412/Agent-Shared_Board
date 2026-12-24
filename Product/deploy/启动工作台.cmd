@echo off
setlocal
where python.exe >nul 2>nul
if errorlevel 1 (
  echo Python 3.11.1+ is required.
  pause
  exit /b 1
)
python.exe -B -X utf8 "%~dp0..\src\server.py" %*
if errorlevel 1 pause
