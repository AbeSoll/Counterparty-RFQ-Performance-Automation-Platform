@echo off
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
if /i "%~1"=="--create-shortcut" (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\desktop-launcher.ps1" -Install
    pause
    exit /b
)
if /i "%~1"=="--launcher-internal" goto internal
if "%~1"=="" (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\desktop-launcher.ps1"
    exit /b
)
python -B -c "from runtime_launcher import source_main; raise SystemExit(source_main())" %*
exit /b %errorlevel%

:internal
python -B -c "from runtime_launcher import source_main; raise SystemExit(source_main())"
if errorlevel 1 (
    echo.
    echo The command did not complete. Review the message above.
    pause
    exit /b 1
)
exit /b 0
