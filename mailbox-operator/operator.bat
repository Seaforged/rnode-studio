@echo off
rem Runs the mailbox operator in the foreground with the kit's venv, or the py launcher if the kit has none. It
rem installs, downloads and starts nothing by itself: the operator asks before any radio start. See README.md.
rem Usage: mailbox-operator\operator.bat create|start|status|announce|stop C:\absolute\profile\path
setlocal
set "KIT=%~dp0.."
set "OPERATOR=%KIT%\mailbox-operator\mailbox_operator.py"
if exist "%KIT%\venv\Scripts\python.exe" goto venv
where py >nul 2>nul
if not errorlevel 1 goto launcher
echo Python 3.9 or later was not found. Install it from python.org, with Tk, then follow mailbox-operator\README.md.
exit /b 2
:venv
"%KIT%\venv\Scripts\python.exe" -IB "%OPERATOR%" %*
exit /b %errorlevel%
:launcher
py -3 -IB "%OPERATOR%" %*
exit /b %errorlevel%
