@echo off
REM ============================================================
REM  x_ibmc one-key start (Windows)
REM
REM  Checks prerequisites, optionally builds what is missing,
REM  then starts the console in the background.
REM
REM  Usage:
REM    start-all.bat                    check + start (no build)
REM    start-all.bat --build-frontend   build the vben SPA first
REM    start-all.bat --build-go         build the Go PXE engine first
REM    start-all.bat --build-all        build both first
REM    start-all.bat --foreground       run in this window (Ctrl+C stops)
REM
REM  Env: XIBMC_PORT / XIBMC_HOST / XIBMC_WEB_DIST / XIBMC_GO_PXE_BIN
REM  Logs: logs\xibmc_{port}.log
REM ============================================================

setlocal EnableDelayedExpansion

cd /d "%~dp0\.."

set "BUILD_FRONTEND=0"
set "BUILD_GO=0"
set "FOREGROUND=0"

:parse_args
if "%~1"=="" goto args_done
if /i "%~1"=="--build-frontend" set "BUILD_FRONTEND=1"
if /i "%~1"=="--build-go"       set "BUILD_GO=1"
if /i "%~1"=="--build-all"      (set "BUILD_FRONTEND=1" & set "BUILD_GO=1")
if /i "%~1"=="--foreground"     set "FOREGROUND=1"
shift
goto parse_args
:args_done

set "PORT=%XIBMC_PORT%"
if "%PORT%"=="" set "PORT=8787"
set "HOST=%XIBMC_HOST%"
if "%HOST%"=="" set "HOST=0.0.0.0"

if not exist "logs" mkdir logs

echo ============================================
echo   x_ibmc one-key start
echo ============================================

REM ---------- 1. Python ----------
where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] python not found, please install Python 3.10+
    pause
    exit /b 1
)
echo [OK] python

REM ---------- 2. Frontend dist ----------
set "WEB_DIST=%~dp0..\web-xibmc\dist"
if "%XIBMC_WEB_DIST%"=="" (
    if exist "%WEB_DIST%\index.html" set "XIBMC_WEB_DIST=%WEB_DIST%"
)
if "%XIBMC_WEB_DIST%"=="" (
    echo [ERROR] frontend dist not found:
    echo          %WEB_DIST%
    echo          build it first: scripts\build-web.bat
    pause
    exit /b 1
)
echo [OK] frontend dist: %XIBMC_WEB_DIST%

REM ---------- 3. Go PXE engine ----------
if "%XIBMC_GO_PXE_BIN%"=="" set "XIBMC_GO_PXE_BIN=%~dp0..\_netboot_ref\bin\netboot.exe"
if exist "%XIBMC_GO_PXE_BIN%" (
    echo [OK] Go PXE engine: %XIBMC_GO_PXE_BIN%
) else (
    echo [WARN] Go PXE engine binary missing: %XIBMC_GO_PXE_BIN%
    echo          PXE network services will not be available until you run:
    echo            python tools_pxe\build_netboot.py
)

REM ---------- 4. Optional builds ----------
if "%BUILD_FRONTEND%"=="1" (
    echo [..] building frontend ^(scripts\build-web.bat^)...
    call "%~dp0build-web.bat"
    if errorlevel 1 (
        echo [ERROR] frontend build failed
        pause
        exit /b 1
    )
    set "XIBMC_WEB_DIST=%WEB_DIST%"
    echo [OK] frontend built
)

if "%BUILD_GO%"=="1" (
    echo [..] building Go PXE engine...
    python tools_pxe\build_netboot.py
    if errorlevel 1 (
        echo [ERROR] Go build failed
        pause
        exit /b 1
    )
    echo [OK] Go PXE engine built
)

REM ---------- 5. Stop anything already running ----------
echo [..] stopping any previous instance...
call "%~dp0stop.bat" %PORT% >nul 2>&1

REM ---------- 6. Start ----------
echo.
echo   Listen : %HOST%:%PORT%
echo   UI     : %XIBMC_WEB_DIST%
echo   Log    : logs\xibmc_%PORT%.log
echo ============================================
echo.

if "%FOREGROUND%"=="1" (
    python -m xibmc --host %HOST% --port %PORT% 2>&1
) else (
    start /b "" python -m xibmc --host %HOST% --port %PORT% >> "logs\xibmc_%PORT%.log" 2>&1
    set /a retry=0
    :wait_start
    set /a retry+=1
    timeout /t 1 >nul
    netstat -ano | findstr ":%PORT% " | findstr LISTENING >nul
    if errorlevel 1 (
        if !retry! lss 20 goto wait_start
        echo [ERROR] service did not start within 20s, check logs\xibmc_%PORT%.log
        exit /b 1
    )
    echo [OK] x_ibmc is running in the background.
    echo      http://127.0.0.1:%PORT%/
    echo      stop with: scripts\stop.bat %PORT%
)

endlocal
