@echo off
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
python -B department_server.py %*
set "RFQ_DEPARTMENT_EXIT=%ERRORLEVEL%"
if not "%RFQ_DEPARTMENT_EXIT%"=="0" (
  echo.
  echo Department access did not start. Review the message above.
  pause
)
exit /b %RFQ_DEPARTMENT_EXIT%
