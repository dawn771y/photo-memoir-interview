@echo off
setlocal
set "APP_ROOT=%~dp0"
if not exist "%APP_ROOT%app.py" goto missing
if not exist "%APP_ROOT%runtime\python.exe" goto missing
"%APP_ROOT%runtime\python.exe" -B "%APP_ROOT%app.py" --open-browser
if errorlevel 1 pause
exit /b

:missing
echo Extract all files from the Windows portable ZIP before starting the app.
pause
exit /b 1
