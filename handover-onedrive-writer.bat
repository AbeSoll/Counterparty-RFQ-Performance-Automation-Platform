@echo off
setlocal
title Counterparty RFQ Platform - Writer Handover

echo ======================================================================
echo    RFQ Platform - OneDrive Writer Handover
echo ======================================================================
echo.
echo Use this only after the previous operator has stopped the RFQ server
echo and confirmed that its final OneDrive snapshot completed successfully.
echo.
set /p "RFQ_CONFIRM=Type TAKEOVER to make this laptop the designated writer: "
if /I not "%RFQ_CONFIRM%"=="TAKEOVER" (
    echo Handover cancelled. No database or OneDrive state was changed.
    pause
    exit /b 1
)

set "RFQ_ONEDRIVE_ALLOW_TAKEOVER=1"
call "%~dp0start-onedrive-local.bat"
