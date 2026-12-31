@echo off
rem Runs the Transport relay in the foreground with the kit's venv, or the py launcher if the kit has none. It
rem installs, downloads and starts nothing by itself: start asks before Transport runs. See README.md.
rem Usage: transport-relay\relay.bat create|check|start|status|stop C:\absolute\profile\path [MINUTES]
setlocal
set "KIT=%~dp0.."
set "RELAY=%KIT%\transport-relay\transport_relay.py"
if exist "%KIT%\venv\Scripts\python.exe" goto venv
where py >nul 2>nul
if not errorlevel 1 goto launcher
echo Python 3.9 or later was not found. Install it from python.org, then follow transport-relay\README.md.
exit /b 2
:venv
"%KIT%\venv\Scripts\python.exe" -IB "%RELAY%" %*
exit /b %errorlevel%
:launcher
py -3 -IB "%RELAY%" %*
exit /b %errorlevel%
