@echo off
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
if "%~1"=="" (
    python -I -B "%~dp0update_insight_scores.py" --apply
) else (
    python -I -B "%~dp0update_insight_scores.py" %*
)
set "RFQ_UPDATE_RESULT=%errorlevel%"
echo.
pause
exit /b %RFQ_UPDATE_RESULT%
