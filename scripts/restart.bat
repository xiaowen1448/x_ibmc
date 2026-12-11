@echo off
REM ============================================================
REM  x_ibmc restart script (Windows)
REM ============================================================

setlocal enabledelayedexpansion

cd /d "%~dp0\.."

set "PORT=%~1"
if "%PORT%"=="" set "PORT=%XIBMC_PORT%"
if "%PORT%"=="" set "PORT=8787"

REM 监听地址：与 start.bat / start-all.bat 保持一致，默认 0.0.0.0。
REM 这里必须显式传 --host：不传则回落到 config.HOST，而它由
REM _detect_lan_ip() 在多网卡机器上探测得出（本机有 6 张网卡：物理网卡 +
REM VMware/VirtualBox/Hyper-V/TAP），结果很可能不是 PXE 部署网卡，导致
REM 服务只监听错误地址——DHCP/TFTP 仍正常，但客户端经 HTTP 拉取
REM menu.ipxe / vmlinuz / initrd 全部连不上，引导链在第二阶段静默断裂。
set "HOST=%~2"
if "%HOST%"=="" set "HOST=%XIBMC_HOST%"
if "%HOST%"=="" set "HOST=0.0.0.0"

set "LOG_DIR=logs"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"
set "LOG_FILE=%LOG_DIR%\xibmc_%PORT%.log"

echo ========================================
echo Restarting x_ibmc on port %PORT%
echo ========================================

REM Step 1: Stop existing process on port
echo [1/4] Stopping existing service...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORT% " ^| findstr "LISTENING"') do (
    echo Found PID %%a on port %PORT%, stopping...
    taskkill //F //PID %%a >nul 2>&1
)

REM Step 2: Wait for port to be released
echo [2/4] Waiting for port %PORT% to be released...
:wait_port
timeout /t 1 >nul
netstat -ano | findstr ":%PORT% " | findstr "LISTENING" >nul
if not errorlevel 1 goto wait_port

REM Step 3: Start service
echo [3/4] Starting x_ibmc on %HOST%:%PORT%...
echo [%date% %time%] Starting x_ibmc >> "%LOG_FILE%"
start /b "" python -m xibmc --host %HOST% --port %PORT% >> "%LOG_FILE%" 2>&1

REM Step 4: Wait and verify
echo [4/4] Waiting for service to start...
set /a retry=0
:wait_start
set /a retry+=1
timeout /t 1 >nul
netstat -ano | findstr ":%PORT% " | findstr "LISTENING" >nul
if errorlevel 1 (
    if !retry! lss 10 goto wait_start
    echo [ERROR] Service failed to start within 10 seconds
    echo Check log: %LOG_FILE%
    pause
    exit /b 1
)

REM Get the actual listening IPs
echo.
echo ========================================
echo x_ibmc started successfully!
echo ========================================
echo.
echo Service URLs:
echo   http://localhost:%PORT%/
echo   http://127.0.0.1:%PORT%/

REM Display listening addresses
for /f "tokens=2,4" %%a in ('netstat -ano ^| findstr ":%PORT% " ^| findstr "LISTENING"') do (
    if "%%a"=="0.0.0.0" (
        echo   http://[YOUR_IP]:%PORT%/  (listening on all interfaces)
    ) else (
        echo   http://%%a:%PORT%/
    )
)

echo.
echo Log file: %LOG_FILE%
echo.
echo Press any key to exit...
pause >nul
endlocal
