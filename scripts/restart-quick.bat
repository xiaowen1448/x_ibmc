@echo off
REM ============================================================
REM  x_ibmc quick restart (Windows, no interaction)
REM ============================================================

cd /d "%~dp0\.."

set "PORT=%~1"
if "%PORT%"=="" set "PORT=%XIBMC_PORT%"
if "%PORT%"=="" set "PORT=8787"

set "LOG_DIR=logs"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"
set "LOG_FILE=%LOG_DIR%\xibmc_%PORT%.log"

echo [%date% %time%] Restarting x_ibmc on port %PORT%... >> "%LOG_FILE%"

REM Stop existing process
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORT% " ^| findstr "LISTENING"') do (
    taskkill //F //PID %%a >nul 2>&1
)

REM Wait for port release
:wait_port
timeout /t 1 >nul
netstat -ano | findstr ":%PORT% " | findstr "LISTENING" >nul
if not errorlevel 1 goto wait_port

REM Start service using PowerShell script
powershell -ExecutionPolicy Bypass -File "%~dp0start-xibmc.ps1" -Port %PORT% >> "%LOG_FILE%" 2>&1

REM Wait for startup
set /a retry=0
:wait_start
set /a retry+=1
timeout /t 1 >nul
netstat -ano | findstr ":%PORT% " | findstr "LISTENING" >nul
if errorlevel 1 (
    if !retry! lss 10 goto wait_start
    echo [ERROR] Service failed to start >> "%LOG_FILE%"
    exit /b 1
)

echo [%date% %time%] x_ibmc started successfully on port %PORT% >> "%LOG_FILE%"
echo OK
