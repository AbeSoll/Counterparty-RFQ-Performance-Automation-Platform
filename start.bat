@echo off
setlocal
title Counterparty RFQ Performance Automation Platform

echo ======================================================================
echo    Counterparty RFQ Performance Automation Platform
echo    GCEM Crude Oil Brent APO Put Spread
echo ======================================================================
echo.

:: 1. Check Python installation
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or not found in system PATH.
    echo Please install Python 3.10+ from https://www.python.org or Windows Store.
    echo.
    pause
    exit /b 1
)

:: 2. Check and install dependencies
echo [1/3] Checking Python dependencies...
pip install -r "%~dp0requirements.txt" --quiet
if errorlevel 1 (
    echo [WARNING] Dependency check had warnings. Attempting to start server anyway...
) else (
    echo [OK] All dependencies verified.
)

:: 3. Launch default browser after 1 second delay
echo [2/3] Preparing web dashboard...
start "" cmd /c "timeout /t 2 /nobreak >nul & start http://localhost:8080"

:: 4. Start the server
echo [3/3] Starting RFQ Automation Server on http://localhost:8080 ...
echo.
echo ======================================================================
echo  Server is LIVE at: http://localhost:8080
echo  Press Ctrl+C in this terminal window to stop the server.
echo ======================================================================
echo.

cd /d "%~dp0"
python web_app.py

if errorlevel 1 (
    echo.
    echo [ERROR] The server stopped unexpectedly.
    pause
)
