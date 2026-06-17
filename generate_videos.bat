@echo off
setlocal

set SCRIPT_DIR=%~dp0
set VENV_DIR=%SCRIPT_DIR%venv

echo === ComfyUI Batch Video Generator ===

if "%~1"=="" (
    echo.
    echo Usage: generate_videos.bat ^<input_dir^> [output_dir] [options]
    echo.
    echo Example:
    echo   generate_videos.bat "D:\Movies\MyFilm\Captures\Cropped\run_482931"
    echo.
    echo Run "python generate_videos.py --help" for the full list of options.
    pause
    exit /b 1
)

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
python -m pip install --upgrade pip --quiet

echo.
echo === Starting batch generation ===
py "%SCRIPT_DIR%generate_videos.py" %*

echo.
pause
