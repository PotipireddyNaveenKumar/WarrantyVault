@echo off
REM ==============================================================================
REM WarrantyVault - Recurring Warranty Expiry Reminder Task Runner
REM Designed for Windows Task Scheduler & Manual CLI execution
REM ==============================================================================

setlocal enabledelayedexpansion

REM Resolve project root dynamically to this script's parent directory
set "SCRIPT_DIR=%~dp0"
for %%I in ("%SCRIPT_DIR%..") do set "PROJECT_DIR=%%~fI"

cd /d "%PROJECT_DIR%"

REM Create logs directory if it does not exist
if not exist "logs" mkdir "logs"

set "LOG_FILE=%PROJECT_DIR%\logs\reminders.log"
set "PYTHON_EXE=%PROJECT_DIR%\.venv\Scripts\python.exe"

REM Check for virtual environment python
if not exist "%PYTHON_EXE%" (
    echo [%DATE% %TIME%] ERROR: Python virtual environment executable not found at %PYTHON_EXE% >> "%LOG_FILE%"
    echo ERROR: Python virtual environment executable not found at %PYTHON_EXE%
    exit /b 1
)

echo ============================================================================== >> "%LOG_FILE%"
echo [%DATE% %TIME%] Starting scheduled warranty reminder check... >> "%LOG_FILE%"

REM Execute flask check-reminders command
"%PYTHON_EXE%" -m flask --app app check-reminders --verbose %* >> "%LOG_FILE%" 2>&1
set "EXIT_CODE=%ERRORLEVEL%"

if %EXIT_CODE% equ 0 (
    echo [%DATE% %TIME%] Reminder check completed successfully. >> "%LOG_FILE%"
) else (
    echo [%DATE% %TIME%] ERROR: Reminder check failed with exit code %EXIT_CODE%. >> "%LOG_FILE%"
)
echo ============================================================================== >> "%LOG_FILE%"

exit /b %EXIT_CODE%

