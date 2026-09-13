@echo off
setlocal enabledelayedexpansion
title Counterparty RFQ Performance Automation Platform - GCEM Crude Oil Brent Hedging

echo ======================================================================
echo    Counterparty RFQ Performance Automation Platform
echo    Group Corporate Treasury & Tax (GCEM) - Brent Hedging Desk
echo ======================================================================
echo.

:: 1. Semakan pemasangan Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python tidak dijumpai dalam sistem PATH.
    echo Sila pasang Python 3.10+ dari https://www.python.org atau Microsoft Store.
    echo.
    pause
    exit /b 1
)

:: 2. Semakan kebergantungan Python (Dependencies)
echo [1/3] Menyemak kebergantungan sistem...
pip install -r "%~dp0requirements.txt" --quiet
if errorlevel 1 (
    echo [AMARAN] Pemeriksaan modul pip ada amaran. Memulakan pelayan...
) else (
    echo [OK] Semua modul disahkan.
)

:: 3. Semakan status OneDrive dan peranan pengendali
echo.
echo [2/3] Menyemak persekitaran OneDrive & status pangkalan data...
for /f "delims=" %%A in ('python "%~dp0onedrive_state.py" launcher-env') do %%A

if not defined LOCALAPPDATA set "LOCALAPPDATA=%USERPROFILE%\AppData\Local"
set "RFQ_LOCAL_DATA_DIR=%LOCALAPPDATA%\PETRONAS\RFQPlatform"
set "RFQ_SESSION_BACKUP_DIR=%RFQ_LOCAL_DATA_DIR%\sessions"

if "%RFQ_LAUNCH_STATUS%"=="no_onedrive" goto mode_no_onedrive
if "%RFQ_LAUNCH_STATUS%"=="remote_writer" goto mode_remote_writer
goto mode_operator

:: ----------------------------------------------------------------------
:: MOD 1: Pengendali Utama (Operator Mode)
:: ----------------------------------------------------------------------
:mode_operator
echo [OK] OneDrive dikesan. Anda adalah Pengendali Berdaftar (%RFQ_CURRENT_WRITER%).
echo Menjalankan dalam Mod Pengendali (Pangkalan data langsung + Sandaran automatik).
echo.

set "RFQ_DB_PATH=%RFQ_LOCAL_DATA_DIR%\rfq_platform.db"
set "RFQ_ONEDRIVE_PUBLISH=1"
set "RFQ_VIEWER_MODE=0"
if not defined RFQ_ONEDRIVE_SNAPSHOT_SECONDS set "RFQ_ONEDRIVE_SNAPSHOT_SECONDS=30"

echo [Langkah 1] Menyediakan pangkalan data tempatan...
python "%~dp0onedrive_state.py" bootstrap --db "%RFQ_DB_PATH%" --shared-dir "%RFQ_ONEDRIVE_STATE_DIR%" --fallback-db "%~dp0data\rfq_platform.db"
if errorlevel 1 goto error_bootstrap

echo [Langkah 2] Menerbitkan snapshot permulaan ke OneDrive...
python "%~dp0onedrive_state.py" publish --db "%RFQ_DB_PATH%" --shared-dir "%RFQ_ONEDRIVE_STATE_DIR%"
if errorlevel 1 goto error_publish
goto start_server

:: ----------------------------------------------------------------------
:: MOD 2: Dikesan Pengendali Lain (Remote Writer Active)
:: ----------------------------------------------------------------------
:mode_remote_writer
echo ======================================================================
echo  [MAKLUMAT PENGENDALI ONEDRIVE]
echo  Pengendali aktif sebelum ini: %RFQ_REMOTE_WRITER%
echo  Masa snapshot terakhir     : %RFQ_SNAPSHOT_TIME%
echo ======================================================================
echo.
echo  Pilih mod operasi untuk laptop ini:
echo.
echo  [1] Mod Paparan Sahaja (Viewer Mode - Disyorkan untuk semakan)
echo      - Buka salinan snapshot terkini daripada OneDrive secara selamat
echo      - Lihat Executive Analytics, data CP, benchmark, dan laporan
echo      - Tiada risiko pertindihan data dengan pengendali utama
echo.
echo  [2] Ambil Alih Sebagai Pengendali (Takeover as Operator)
echo      - Gunakan ini jika pengendali sebelum ini (%RFQ_REMOTE_WRITER%) offline / cuti
echo      - Muat turun data terkini dan jadikan laptop ini Operator baharu
echo.
echo  [3] Mod Tempatan Luar Talian (Local Offline Mode)
echo      - Buka database komputer ini sahaja tanpa sambungan OneDrive
echo.
echo ======================================================================
set "RFQ_CHOICE=1"
set /p "RFQ_CHOICE=Pilihan anda [1/2/3] (Tekan Enter untuk pilihan 1): "

if "%RFQ_CHOICE%"=="2" goto do_takeover
if "%RFQ_CHOICE%"=="3" goto mode_no_onedrive

:: Default / Choice 1: Viewer Mode
echo.
echo [INFO] Menyelaras snapshot terkini daripada OneDrive untuk Mod Paparan...
set "RFQ_DB_PATH=%RFQ_LOCAL_DATA_DIR%\rfq_viewer.db"
set "RFQ_VIEWER_MODE=1"
set "RFQ_ONEDRIVE_PUBLISH=0"

python "%~dp0onedrive_state.py" viewer-bootstrap --db "%RFQ_DB_PATH%" --shared-dir "%RFQ_ONEDRIVE_STATE_DIR%" --fallback-db "%~dp0data\rfq_platform.db"
if errorlevel 1 goto error_bootstrap
goto start_server

:do_takeover
echo.
echo [INFO] Mengambil alih peranan Operator daripada %RFQ_REMOTE_WRITER%...
set "RFQ_DB_PATH=%RFQ_LOCAL_DATA_DIR%\rfq_platform.db"
set "RFQ_ONEDRIVE_ALLOW_TAKEOVER=1"
set "RFQ_ONEDRIVE_PUBLISH=1"
set "RFQ_VIEWER_MODE=0"
if not defined RFQ_ONEDRIVE_SNAPSHOT_SECONDS set "RFQ_ONEDRIVE_SNAPSHOT_SECONDS=30"

python "%~dp0onedrive_state.py" bootstrap --db "%RFQ_DB_PATH%" --shared-dir "%RFQ_ONEDRIVE_STATE_DIR%" --fallback-db "%~dp0data\rfq_platform.db"
if errorlevel 1 goto error_bootstrap

python "%~dp0onedrive_state.py" publish --db "%RFQ_DB_PATH%" --shared-dir "%RFQ_ONEDRIVE_STATE_DIR%"
if errorlevel 1 goto error_publish

set "RFQ_ONEDRIVE_ALLOW_TAKEOVER="
goto start_server

:: ----------------------------------------------------------------------
:: MOD 3: Tiada OneDrive / Mod Luar Talian (Local Offline Mode)
:: ----------------------------------------------------------------------
:mode_no_onedrive
echo.
echo [INFO] Folder OneDrive korporat tidak dikesan / Mod Luar Talian dipilih.
echo Menjalankan dalam Mod Pembangunan Tempatan.
echo.
set "RFQ_VIEWER_MODE=0"
set "RFQ_ONEDRIVE_PUBLISH=0"
goto start_server

:: ----------------------------------------------------------------------
:: Pelancaran Pelayan & Pelayar Web
:: ----------------------------------------------------------------------
:start_server
echo.
echo [3/3] Memulakan Pelayan RFQ Automation...
echo Pangkalan data: %RFQ_DB_PATH%
if "%RFQ_VIEWER_MODE%"=="1" (
    echo Status mod    : MOD PAPARAN (READ-ONLY VIEWER)
) else (
    echo Status mod    : MOD PENGENDALI (OPERATOR / WRITER)
)
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul & start http://localhost:8080"

cd /d "%~dp0"
python web_app.py

if errorlevel 1 (
    echo.
    echo [ERROR] Pelayan berhenti secara tidak dijangka.
    pause
)
exit /b 0

:error_bootstrap
echo.
echo [ERROR] Gagal menyediakan pangkalan data tempatan daripada OneDrive.
pause
exit /b 1

:error_publish
echo.
echo [ERROR] Gagal mengesahkan peranan Operator atau menerbitkan snapshot OneDrive.
pause
exit /b 1
