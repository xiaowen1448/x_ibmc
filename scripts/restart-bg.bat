@echo off
REM ============================================================
REM  x_ibmc background restart (Windows)
REM  Usage: restart-bg.bat [port] [host]
REM ============================================================

set "PORT=%~1"
if "%PORT%"=="" set "PORT=%XIBMC_PORT%"
if "%PORT%"=="" set "PORT=8787"

set "HOST=%~2"
if "%HOST%"=="" set "HOST=%XIBMC_HOST%"

REM Stop existing process
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORT% " ^| findstr "LISTENING"') do (
    taskkill //F //PID %%a >nul 2>&1
)

timeout /t 2 /nobreak >nul

REM Start using PowerShell script
if "%HOST%"=="" (
    powershell -ExecutionPolicy Bypass -File "%~dp0start-xibmc.ps1" -Port %PORT%
) else (
    powershell -ExecutionPolicy Bypass -File "%~dp0start-xibmc.ps1" -Port %PORT% -ListenAddress %HOST%
)
