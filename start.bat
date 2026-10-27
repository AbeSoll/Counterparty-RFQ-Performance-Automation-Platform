@echo off
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
if /i "%~1"=="--setup-avg-vol" goto setup_avg_vol
if /i "%~1"=="--calibrate-ovml" goto calibrate_ovml
if /i "%~1"=="--check-ovml" goto check_ovml
if /i "%~1"=="--check" goto check_only
if /i "%~1"=="--create-shortcut" (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\desktop-launcher.ps1" -Install
    pause
    exit /b
)
if /i not "%~1"=="--launcher-internal" (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\desktop-launcher.ps1"
    exit /b
)
setlocal enabledelayedexpansion
title Counterparty RFQ Performance Automation Platform - GCEM Crude Oil Brent Hedging

echo ======================================================================
echo    Counterparty RFQ Performance Automation Platform
echo    Group Corporate Treasury and Tax (GCEM) - Brent Hedging Desk
echo ======================================================================
echo.

:: 1. Verify Python installation
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python was not found in your system PATH.
    echo Please install Python 3.10+ from https://www.python.org or the Microsoft Store.
    echo.
    pause
    exit /b 1
)

:: 2. Verify Python dependencies
echo [1/3] Checking system dependencies...
call :check_dependencies
if errorlevel 1 (
    echo [ERROR] Required packages are missing. Ask support to install requirements.txt.
    pause
    exit /b 1
) else (
    echo [OK] All dependencies verified.
)

:: 3. Check OneDrive environment and operator role
echo.
echo [2/3] Checking OneDrive environment and database status...
for /f "delims=" %%A in ('python "%~dp0onedrive_state.py" launcher-env') do %%A

if not defined LOCALAPPDATA set "LOCALAPPDATA=%USERPROFILE%\AppData\Local"
set "RFQ_LOCAL_DATA_DIR=%LOCALAPPDATA%\PETRONAS\RFQPlatform"
set "RFQ_SESSION_BACKUP_DIR=%RFQ_LOCAL_DATA_DIR%\sessions"

if "%RFQ_LAUNCH_STATUS%"=="no_onedrive" goto menu_no_onedrive
if "%RFQ_LAUNCH_STATUS%"=="remote_writer" goto menu_remote_writer
goto menu_same_writer

:: ----------------------------------------------------------------------
:: MENU A: Current machine is the registered Operator (or first setup)
:: ----------------------------------------------------------------------
:menu_same_writer
echo.
echo ======================================================================
echo  [ONEDRIVE ENVIRONMENT STATUS]
echo  Signed-in Account   : %USERDOMAIN%\%USERNAME%
echo  Registered Machine  : %RFQ_CURRENT_WRITER%
echo  Current Machine     : %RFQ_CURRENT_WRITER% (Primary Operator)
echo ======================================================================
echo.
echo  Select operating mode for this session:
echo.
echo  [1] Operator Mode (Recommended for daily operations)
echo      - Full access: Create RFQs, parse CP quotes, and approve quotes
echo      - Automatic snapshot backups to OneDrive every 30 seconds
echo.
echo  [2] Read-Only Viewer Mode
echo      - Open snapshot replica to review Executive Analytics and reports
echo      - Safe mode: No modifications are saved or pushed to OneDrive
echo.
echo  [3] Local Offline Mode
echo      - Run local machine database only without OneDrive connection
echo.
echo ======================================================================
set "RFQ_CHOICE=1"
set /p "RFQ_CHOICE=Your choice [1/2/3] (Press Enter for [1] Operator Mode): "

if "%RFQ_CHOICE%"=="2" goto do_viewer_mode
if "%RFQ_CHOICE%"=="3" goto mode_no_onedrive
goto do_operator_mode

:: ----------------------------------------------------------------------
:: MENU B: Another machine is registered as Operator (Remote Writer Active)
:: ----------------------------------------------------------------------
:menu_remote_writer
echo.
echo ======================================================================
echo  [ONEDRIVE ENVIRONMENT STATUS]
echo  Previous Active Operator : %RFQ_REMOTE_WRITER%
echo  Current Machine          : %RFQ_CURRENT_WRITER%
echo  Last Snapshot Timestamp  : %RFQ_SNAPSHOT_TIME%
echo ======================================================================
echo.
echo  Select operating mode for this session:
echo.
echo  [1] Read-Only Viewer Mode (Recommended for review)
echo      - Open latest OneDrive snapshot replica safely
echo      - Review Executive Analytics, CP quotes, benchmarks, and exports
echo      - Zero risk of data conflict with primary operator (%RFQ_REMOTE_WRITER%)
echo.
echo  [2] Take Over as Active Operator
echo      - Use this if previous operator (%RFQ_REMOTE_WRITER%) is offline or on leave
echo      - Syncs latest data and registers this machine as the new Operator
echo.
echo  [3] Local Offline Mode
echo      - Run local machine database only without OneDrive connection
echo.
echo ======================================================================
set "RFQ_CHOICE=1"
set /p "RFQ_CHOICE=Your choice [1/2/3] (Press Enter for [1] Viewer Mode): "

if "%RFQ_CHOICE%"=="2" goto do_takeover
if "%RFQ_CHOICE%"=="3" goto mode_no_onedrive
goto do_viewer_mode

:: ----------------------------------------------------------------------
:: EXECUTION: Operator Mode
:: ----------------------------------------------------------------------
:do_operator_mode
echo.
echo [INFO] Launching in Operator Mode...
set "RFQ_DB_PATH=%RFQ_LOCAL_DATA_DIR%\rfq_platform.db"
set "RFQ_ONEDRIVE_PUBLISH=1"
set "RFQ_VIEWER_MODE=0"
if not defined RFQ_ONEDRIVE_SNAPSHOT_SECONDS set "RFQ_ONEDRIVE_SNAPSHOT_SECONDS=30"

echo [Step 1/2] Preparing local operational database...
python "%~dp0onedrive_state.py" bootstrap --db "%RFQ_DB_PATH%" --shared-dir "%RFQ_ONEDRIVE_STATE_DIR%" --fallback-db "%~dp0data\rfq_platform.db"
if errorlevel 1 goto error_bootstrap

echo [Step 2/2] Publishing startup snapshot to OneDrive...
python "%~dp0onedrive_state.py" publish --db "%RFQ_DB_PATH%" --shared-dir "%RFQ_ONEDRIVE_STATE_DIR%"
if errorlevel 1 goto error_publish
goto start_server

:: ----------------------------------------------------------------------
:: EXECUTION: Takeover as Operator
:: ----------------------------------------------------------------------
:do_takeover
echo.
echo [INFO] Taking over Operator role from %RFQ_REMOTE_WRITER%...
set "RFQ_DB_PATH=%RFQ_LOCAL_DATA_DIR%\rfq_platform.db"
set "RFQ_ONEDRIVE_ALLOW_TAKEOVER=1"
set "RFQ_ONEDRIVE_PUBLISH=1"
set "RFQ_VIEWER_MODE=0"
if not defined RFQ_ONEDRIVE_SNAPSHOT_SECONDS set "RFQ_ONEDRIVE_SNAPSHOT_SECONDS=30"

echo [Step 1/2] Syncing and restoring latest data from OneDrive...
python "%~dp0onedrive_state.py" bootstrap --db "%RFQ_DB_PATH%" --shared-dir "%RFQ_ONEDRIVE_STATE_DIR%" --fallback-db "%~dp0data\rfq_platform.db"
if errorlevel 1 goto error_bootstrap

echo [Step 2/2] Registering this machine as the new Operator...
python "%~dp0onedrive_state.py" publish --db "%RFQ_DB_PATH%" --shared-dir "%RFQ_ONEDRIVE_STATE_DIR%"
if errorlevel 1 goto error_publish

set "RFQ_ONEDRIVE_ALLOW_TAKEOVER="
goto start_server

:: ----------------------------------------------------------------------
:: EXECUTION: Read-Only Viewer Mode
:: ----------------------------------------------------------------------
:do_viewer_mode
echo.
echo [INFO] Syncing latest snapshot from OneDrive for Read-Only Viewer Mode...
set "RFQ_DB_PATH=%RFQ_LOCAL_DATA_DIR%\rfq_viewer.db"
set "RFQ_VIEWER_MODE=1"
set "RFQ_ONEDRIVE_PUBLISH=0"

python "%~dp0onedrive_state.py" viewer-bootstrap --db "%RFQ_DB_PATH%" --shared-dir "%RFQ_ONEDRIVE_STATE_DIR%" --fallback-db "%~dp0data\rfq_platform.db"
if errorlevel 1 goto error_bootstrap
goto start_server

:: ----------------------------------------------------------------------
:: EXECUTION: Local Offline Mode
:: ----------------------------------------------------------------------
:menu_no_onedrive
:mode_no_onedrive
echo.
echo [INFO] Local Offline Mode active (OneDrive connection disabled).
set "RFQ_VIEWER_MODE=0"
set "RFQ_ONEDRIVE_PUBLISH=0"
set "RFQ_DB_PATH=%~dp0data\rfq_platform.db"
goto start_server

:: ----------------------------------------------------------------------
:: Server and Browser Launch
:: ----------------------------------------------------------------------
:start_server
echo.
echo [3/3] Starting RFQ Automation Server...
echo Database path  : %RFQ_DB_PATH%
if "%RFQ_VIEWER_MODE%"=="1" (
    echo Operating role : READ-ONLY VIEWER MODE
) else (
echo Operating role : OPERATOR MODE ^(ACTIVE WRITER^)
)
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul & start http://localhost:8080"

cd /d "%~dp0"
python -B web_app.py

if errorlevel 1 (
    echo.
    echo [ERROR] The server stopped unexpectedly.
    pause
    exit /b 1
)
exit /b 0

:error_bootstrap
echo.
echo [ERROR] Failed to prepare local database from OneDrive.
pause
exit /b 1

:error_publish
echo.
echo [ERROR] Failed to validate Operator role or publish OneDrive snapshot.
pause
exit /b 1

:check_dependencies
python -B -c "import sys; from runtime_launcher import check_dependencies; failures, warnings = check_dependencies(); [print('Warning: ' + item) for item in warnings]; [print('Error: ' + item) for item in failures]; print('Required dependencies verified.' if not failures else 'Setup check failed.'); sys.exit(2 if failures else 0)"
exit /b %errorlevel%

:check_only
call :check_dependencies
exit /b %errorlevel%

:setup_avg_vol
python -B "%~dp0bbg_avg_vol_setup.py"
exit /b %errorlevel%

:calibrate_ovml
python -B "%~dp0bbg_ovml_bot.py" calibrate
exit /b %errorlevel%

:check_ovml
python -B "%~dp0bbg_ovml_bot.py" status
exit /b %errorlevel%
