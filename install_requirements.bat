@echo off
setlocal
cd /d "%~dp0" || exit /b 1
@if not exist ".venv" mkdir ".venv"
type nul > ".venv\setup.pending" || goto failed
if not exist "requirements.txt" (
    echo Missing requirements.txt
    goto failed
)
if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
del ".venv\setup.pending"
echo Dependencies installed successfully.
if /i not "%~1"=="--auto" pause
exit /b 0

:failed
echo Could not prepare the virtual environment.
if /i not "%~1"=="--auto" pause
exit /b 1
