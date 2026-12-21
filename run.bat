@echo off
setlocal
cd /d "%~dp0" || exit /b 1
echo Checking for repository updates...
git fetch origin

git status -uno | findstr "behind" >nul
if %errorlevel% equ 0 (
    echo Updates found in remote repository!
    echo Performing automatic code update...
    git pull origin
    echo.
    echo Code successfully updated!
    echo.
)

echo.
if not exist ".venv\Scripts\python.exe" goto setup
if exist ".venv\setup.pending" goto setup
goto launch

:setup
call install_requirements.bat --auto
if errorlevel 1 (
    echo Setup failed. Run run.bat again to retry.
    pause
    exit /b 1
)

:launch
echo Starting IP Camera Manager...
".venv\Scripts\python.exe" main.py
if errorlevel 1 (
    echo Startup failed. If dependencies are missing, run install_requirements.bat.
    pause
    exit /b 1
)
