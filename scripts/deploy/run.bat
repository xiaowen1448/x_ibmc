@echo off
REM ============================================================
REM  x_ibmc 启动（Windows，后台运行）
REM  用法: run.bat               后台启动，日志写 logs\xibmc_<端口>.log
REM        run.bat --foreground  前台运行（Ctrl+C 停止，方便看日志）
REM
REM  配置来源：xibmc.env。程序启动时由 xibmc/envfile.py 自行加载，
REM  这里只额外读出端口，用于日志文件名与清理占用端口的旧实例。
REM
REM  注意：本文件由 scripts\package.py 打包时转成 cp936(GBK) + CRLF 输出。
REM ============================================================
setlocal EnableDelayedExpansion
cd /d "%~dp0"

set "VENV_PY=.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    echo [ERROR] 尚未安装，请先运行 install.bat
    pause
    exit /b 1
)

REM ---------- 端口（xibmc.env 优先，缺省 8787） ----------
set "PORT=8787"
if exist "xibmc.env" (
    for /f "usebackq tokens=1,* delims==" %%a in ("xibmc.env") do (
        if /i "%%a"=="XIBMC_PORT" if not "%%b"=="" set "PORT=%%b"
    )
)
REM 端口必须是纯数字，否则后面 netstat / findstr 的匹配会失效
echo !PORT!| findstr /r "^[0-9][0-9]*$" >nul || set "PORT=8787"

REM ---------- 停掉旧实例，避免端口占用导致启动失败 ----------
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":%PORT% " ^| findstr LISTENING') do (
    echo [..] 停止旧实例 PID %%p
    taskkill /f /pid %%p >nul 2>&1
)

if not exist "logs" mkdir logs
set "LOGFILE=logs\xibmc_%PORT%.log"

if /i "%~1"=="--foreground" (
    echo 前台运行：http://127.0.0.1:%PORT%/ （Ctrl+C 停止）
    "%VENV_PY%" -m xibmc --port %PORT%
    exit /b %errorlevel%
)

echo [..] 后台启动 ...
REM 必须套一层 cmd /c：直接给 start /b 加重定向时，重定向绑定的是 start 自身，
REM 子进程的输出会漏到当前控制台而不是日志文件。
start "" /b cmd /c ""%VENV_PY%" -m xibmc --port %PORT% >> "%LOGFILE%" 2>&1"

set /a retry=0
:wait_start
set /a retry+=1
timeout /t 1 >nul
netstat -ano | findstr ":%PORT% " | findstr LISTENING >nul
if errorlevel 1 (
    if !retry! lss 30 goto wait_start
    echo [ERROR] 30 秒内未起来，请查看 %LOGFILE%
    echo         常见原因：端口被占用、依赖缺失、xibmc.env 配置有误
    if exist "%LOGFILE%" (
        echo         日志末尾：
        powershell -NoProfile -Command "Get-Content -LiteralPath '%LOGFILE%' -Tail 15" 2>nul
    )
    exit /b 1
)

REM 取出实际监听地址，区分 0.0.0.0（对外可访问）与 127.0.0.1（仅本机）
set "BIND=0.0.0.0"
for /f "tokens=2" %%a in ('netstat -ano ^| findstr ":%PORT% " ^| findstr LISTENING') do (
    for /f "delims=:" %%b in ("%%a") do set "BIND=%%b"
)

echo.
echo [OK] x_ibmc 已在后台运行
if "!BIND!"=="0.0.0.0" (
    echo      本机访问 : http://127.0.0.1:%PORT%/
    echo      局域网   : http://^<本机IP^>:%PORT%/  ^（PXE / 虚拟媒体可被 BMC 与客户端访问^）
) else (
    echo      本机访问 : http://!BIND!:%PORT%/
    echo      提示     : 当前仅绑定 !BIND!，其他机器无法访问；
    echo                 如需 PXE 引导，请把 xibmc.env 的 XIBMC_HOST 改为 0.0.0.0
)
echo      日志     : %LOGFILE%
echo      停止     : stop.bat
exit /b 0
