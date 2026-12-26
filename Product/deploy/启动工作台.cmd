@echo off
setlocal DisableDelayedExpansion
set "runtime=%AGENTBOARD_PYTHON%"
if not defined runtime for %%P in (python.exe) do set "runtime=%%~$PATH:P"
if not defined runtime goto missing
if not exist "%runtime%" goto missing
"%runtime%" -B -X utf8 "%~dp0..\src\server.py" %*
set "rc=%errorlevel%"
if "%rc%"=="0" exit /b 0
goto failed

:missing
echo Python not found. Set AGENTBOARD_PYTHON to the full path of Python 3.14.6 with Tk. 1>&2
set "rc=1"
:failed
if "%~1"=="" pause
exit /b %rc%
