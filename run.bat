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
echo Starting IP Camera Manager...
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" main.py
) else (
    python main.py
)
if errorlevel 1 (
    echo Startup failed. If dependencies are missing, run install_requirements.bat.
    pause
    exit /b 1
)
