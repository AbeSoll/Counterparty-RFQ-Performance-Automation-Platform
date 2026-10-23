@echo off
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
if /i "%~1"=="--setup-avg-vol" (
    python -B bbg_avg_vol_setup.py
    goto outcome
)
if /i "%~1"=="--create-shortcut" (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\desktop-launcher.ps1" -Install
    exit /b
)
if /i "%~1"=="--launcher-internal" (
    goto internal
)
if "%~1"=="" (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\desktop-launcher.ps1"
    exit /b
)
python -B runtime_launcher.py %*
goto outcome
:internal
python -B runtime_launcher.py
:outcome
if errorlevel 1 (
    echo.
    echo The RFQ system did not start. Review the message above.
    pause
    exit /b 1
)
exit /b 0
