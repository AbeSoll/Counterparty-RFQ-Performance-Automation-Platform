@echo off
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
python -I -B "%~dp0shared_release_launcher.py" %*
if "%errorlevel%"=="130" exit /b 0
if errorlevel 1 (
    echo.
    echo RFQ did not start. Review the message above.
    pause
    exit /b 1
)
exit /b 0
