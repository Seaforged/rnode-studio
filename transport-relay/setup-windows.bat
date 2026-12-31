@echo off
rem Makes or checks the kit's own venv from six local wheel files, without a network: see setup_windows.py beside
rem this file and README.md. It runs that file with CPython 3.11 from the py launcher. It downloads nothing.
rem Usage, from any folder: transport-relay\setup-windows.bat install "C:\folder with the six wheel files"
rem                         transport-relay\setup-windows.bat check
setlocal
where py >nul 2>nul
if errorlevel 1 goto nolauncher
py -3.11 -IB "%~dp0setup_windows.py" %*
set "CODE=%errorlevel%"
if "%CODE%"=="103" echo The py launcher found no Python 3.11. Install CPython 3.11, 64-bit, from python.org.
exit /b %CODE%
:nolauncher
echo The py launcher was not found. Install CPython 3.11, 64-bit, from python.org, then run this again.
exit /b 2
