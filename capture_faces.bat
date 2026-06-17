@echo off
setlocal

set SCRIPT_DIR=%~dp0
set VENV_DIR=%SCRIPT_DIR%venv

echo === Movie Face Capture ===

if "%~1"=="" (
    echo.
    echo Usage: capture_faces.bat --output "C:\path\to\output" [options]
    echo.
    echo Example:
    echo   capture_faces.bat --output "D:\Movies\MyFilm\Captures" --target 100 --candidates 400
    echo.
    echo Run "python capture_faces.py --help" for the full list of options.
    echo.
    echo NOTE: VLC must already be running with its HTTP interface enabled
    echo       and the movie loaded ^(see README^).
    pause
    exit /b 1
)

:: Create venv if it doesn't exist
if not exist "%VENV_DIR%\Scripts\activate.bat" (
    echo Creating virtual environment...
    py -m venv "%VENV_DIR%"
    if errorlevel 1 (
        echo ERROR: Failed to create virtual environment.
        pause
        exit /b 1
    )
)

call "%VENV_DIR%\Scripts\activate.bat"

echo Installing dependencies...
pip install pillow opencv-python --quiet

echo.
echo === Starting Face Capture ===
py "%SCRIPT_DIR%capture_faces.py" %*

echo.
pause
