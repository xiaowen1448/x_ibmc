@echo off
REM ============================================================
REM  x_ibmc stop script (Windows)
REM  Usage: stop.bat [port]
REM  Default port 8787, env var XIBMC_PORT or arg override
REM
REM  Stops, in order:
REM    1. the FastAPI console listening on %PORT%
REM    2. the Go PXE engine (netboot) child process, if any
REM  Step 2 matters: taskkill /F on the console does not run the
REM  graceful shutdown, so netboot can survive as an orphan and
REM  keep ports 67/69/4011/8788 busy.
REM ============================================================

setlocal EnableDelayedExpansion

set "PORT=%~1"
if "%PORT%"=="" set "PORT=%XIBMC_PORT%"
if "%PORT%"=="" set "PORT=8787"

cd /d "%~dp0\.."

echo Stopping x_ibmc on port %PORT%...

set "FOUND=0"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORT% " ^| findstr LISTENING') do (
    set "FOUND=1"
    taskkill /F /PID %%a >nul 2>&1
    if !errorlevel! equ 0 (
        echo Stopped console PID %%a
    ) else (
        echo Failed to stop PID %%a
    )
)

if "!FOUND!"=="0" (
    echo No process listening on port %PORT%
)

echo Stopping Go PXE engine ^(netboot^)...
python tools_pxe\stop_go_engine.py

endlocal
