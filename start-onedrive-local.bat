@echo off
setlocal
title Counterparty RFQ Platform - OneDrive Local Operator

echo ======================================================================
echo    RFQ Platform - OneDrive Local Single-Writer Mode
echo ======================================================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or not found in system PATH.
    pause
    exit /b 1
)

if defined RFQ_ONEDRIVE_STATE_DIR goto shared_path_ready
if defined OneDriveCommercial set "RFQ_OD_ROOT=%OneDriveCommercial%"
if defined RFQ_OD_ROOT goto detected_onedrive
if defined OneDrive set "RFQ_OD_ROOT=%OneDrive%"
if defined RFQ_OD_ROOT echo [WARNING] Corporate OneDrive was not detected; verify this is an approved location.
if defined RFQ_OD_ROOT goto detected_onedrive

echo [ERROR] OneDrive was not detected on this Windows account.
echo Set RFQ_ONEDRIVE_STATE_DIR to the approved shared folder and try again.
pause
exit /b 1

:detected_onedrive
set "RFQ_ONEDRIVE_STATE_DIR=%RFQ_OD_ROOT%\Counterparty RFQ Platform\Shared State"

:shared_path_ready
if not defined LOCALAPPDATA (
    echo [ERROR] LOCALAPPDATA is unavailable.
    pause
    exit /b 1
)

set "RFQ_LOCAL_DATA_DIR=%LOCALAPPDATA%\PETRONAS\RFQPlatform"
set "RFQ_DB_PATH=%RFQ_LOCAL_DATA_DIR%\rfq_platform.db"
set "RFQ_SESSION_BACKUP_DIR=%RFQ_LOCAL_DATA_DIR%\sessions"
set "RFQ_ONEDRIVE_PUBLISH=1"
if not defined RFQ_ONEDRIVE_SNAPSHOT_SECONDS set "RFQ_ONEDRIVE_SNAPSHOT_SECONDS=30"

echo [1/3] Preparing local operational database...
python "%~dp0onedrive_state.py" bootstrap --db "%RFQ_DB_PATH%" --shared-dir "%RFQ_ONEDRIVE_STATE_DIR%" --fallback-db "%~dp0data\rfq_platform.db"
if errorlevel 1 (
    echo.
    echo [ERROR] Safe OneDrive bootstrap failed. The RFQ server was not started.
    pause
    exit /b 1
)

echo.
echo [2/3] Validating writer role and publishing startup snapshot...
python "%~dp0onedrive_state.py" publish --db "%RFQ_DB_PATH%" --shared-dir "%RFQ_ONEDRIVE_STATE_DIR%"
if errorlevel 1 (
    echo.
    echo [ERROR] Writer validation or startup snapshot failed. The RFQ server was not started.
    pause
    exit /b 1
)

:: A handover grant is deliberately single-use. The successful preflight above
:: records this computer as writer; the long-running server receives no standing
:: permission to reclaim the role later.
set "RFQ_ONEDRIVE_ALLOW_TAKEOVER="

echo.
echo [3/3] Starting the designated local operator instance...
echo Local database : %RFQ_DB_PATH%
echo OneDrive backup: %RFQ_ONEDRIVE_STATE_DIR%
echo.
echo IMPORTANT: Run this writer mode on one designated laptop only.
echo.

call "%~dp0start.bat"
