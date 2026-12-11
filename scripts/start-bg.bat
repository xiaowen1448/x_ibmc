@echo off
REM ============================================================
REM  x_ibmc background start (Windows)
REM  Usage: start-bg.bat [port] [host]
REM  Logs: logs\xibmc_{port}.log
REM ============================================================

setlocal

cd /d "%~dp0\.."

set "PORT=%~1"
if "%PORT%"=="" set "PORT=%XIBMC_PORT%"
if "%PORT%"=="" set "PORT=8787"

set "HOST=%~2"
if "%HOST%"=="" set "HOST=%XIBMC_HOST%"

set "LOG_DIR=logs"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"
set "LOG_FILE=%LOG_DIR%\xibmc_%PORT%.log"

REM 若 HOST 为空（未显式配置），则不传 --host，由 Python 自动检测局域网 IP
if "%HOST%"=="" (
    echo Starting x_ibmc in background... (auto-detect LAN IP)
    echo Log: %LOG_FILE%
    echo [%date% %time%] Starting x_ibmc on port %PORT%... >> "%LOG_FILE%"
    powershell -ExecutionPolicy Bypass -File "%~dp0start-xibmc.ps1" -Port %PORT% >> "%LOG_FILE%" 2>&1
) else (
    echo Starting x_ibmc in background... URL: http://%HOST%:%PORT%/
    echo Log: %LOG_FILE%
    echo [%date% %time%] Starting x_ibmc on %HOST%:%PORT%... >> "%LOG_FILE%"
    powershell -ExecutionPolicy Bypass -File "%~dp0start-xibmc.ps1" -Port %PORT% -ListenAddress %HOST% >> "%LOG_FILE%" 2>&1
)

timeout /t 3 /nobreak >nul

netstat -ano | findstr ":%PORT% " | findstr LISTENING >nul
if errorlevel 1 (
    echo [WARN] Port %PORT% not listening, startup may have failed. Check logs.
) else (
    echo [OK] x_ibmc running in background.
)

endlocal
