@echo off
REM ============================================================
REM  x_ibmc 停止（Windows）
REM ============================================================
setlocal
cd /d "%~dp0"

set "PORT=8787"
if exist "xibmc.env" (
    for /f "usebackq tokens=1,* delims==" %%a in ("xibmc.env") do (
        if /i "%%a"=="XIBMC_PORT" if not "%%b"=="" set "PORT=%%b"
    )
)

echo 停止 x_ibmc（端口 %PORT%）...
set "STOPPED=0"
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":%PORT% " ^| findstr LISTENING') do (
    taskkill /f /pid %%p >nul 2>&1 && set "STOPPED=1"
)
if "%STOPPED%"=="1" (echo [OK] 已停止) else (echo [--] 没有在运行的实例)

REM Go PXE 引擎是 Python 托管的子进程，主进程退出时会一起结束；
REM 这里兜底再按名字杀一次，避免残留占用 67/69 端口。
taskkill /f /im netboot.exe >nul 2>&1
exit /b 0
