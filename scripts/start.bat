@echo off
REM ============================================================
REM  x_ibmc start script (Windows)
REM  Usage: start.bat [port] [host]
REM  Default: port 8787, host 0.0.0.0 (listen on all NICs)
REM           start.bat 8787 127.0.0.1     -> local only
REM           start.bat 9000 192.168.1.10  -> single NIC
REM  Env vars XIBMC_PORT / XIBMC_HOST take priority over args
REM  NOTE: keep this header ASCII - cmd.exe mis-parses multi-line
REM        Chinese REM blocks and prints a bogus ".bat" error.
REM ============================================================

setlocal

cd /d "%~dp0\.."

REM Port: arg1 > env > default 8787
set "PORT=%~1"
if "%PORT%"=="" set "PORT=%XIBMC_PORT%"
if "%PORT%"=="" set "PORT=8787"

REM Host: arg2 > env > default 0.0.0.0
REM 0.0.0.0 = 监听本机所有网卡地址（局域网其它设备可直接访问控制台）；
REM 只允许本机访问传 127.0.0.1，只开放某个网卡传该网卡 IP。
set "HOST=%~2"
if "%HOST%"=="" set "HOST=%XIBMC_HOST%"
if "%HOST%"=="" set "HOST=0.0.0.0"

REM Data dir
if "%XIBMC_DATA_DIR%"=="" set "XIBMC_DATA_DIR=%CD%\data"

REM Frontend dist: the web-xibmc SPA build (web-xibmc/dist).
REM   set XIBMC_WEB_DIST=<path>    -> use a custom dist
if "%XIBMC_WEB_DIST%"=="" set "XIBMC_WEB_DIST=%~dp0..\web-xibmc\dist"

REM Check if port already in use
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORT% " ^| findstr LISTENING') do (
    echo [WARN] Port %PORT% in use by PID %%a, stopping...
    taskkill /F /PID %%a >nul 2>&1
    timeout /t 2 /nobreak >nul
)

REM Check Python
where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] python not found, please install Python 3.10+
    pause
    exit /b 1
)

if not exist "logs" mkdir logs

echo ============================================
echo   x_ibmc Console
echo   Listen: %HOST%:%PORT%
REM 用 goto 而不是 if/else 块：powershell 命令里含括号，在批处理块内会被当成块结束符
if "%HOST%"=="0.0.0.0" goto hint_all
echo   URL: http://%HOST%:%PORT%/
goto hint_done
:hint_all
REM 0.0.0.0 只是绑定通配地址，不能拿来访问；列出本机局域网 IP 方便直接点
powershell -NoProfile -Command "$ips = Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | Select-Object -ExpandProperty IPAddress; foreach ($ip in $ips) { '  Access: http://{0}:%PORT%/' -f $ip }"
:hint_done
echo   Data dir: %XIBMC_DATA_DIR%
echo   UI: %XIBMC_WEB_DIST%
echo ============================================
echo.

REM 直接运行 Python，2>&1 合并 stderr 到 stdout（CMD 原生支持，无 NativeCommandError）
python -m xibmc --host %HOST% --port %PORT% 2>&1

endlocal
