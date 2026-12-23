@echo off
setlocal
cd /d "%~dp0\.."

set "PORT=%~1"
if not defined PORT (
    if exist "xibmc.env" (
        for /f "usebackq tokens=1,* delims==" %%a in ("xibmc.env") do (
            if /i "%%a"=="XIBMC_PORT" if not "%%b"=="" set "PORT=%%b"
        )
    )
)
if not defined PORT set "PORT=8787"
echo %PORT%| findstr /r "^[0-9][0-9]*$" >nul || set "PORT=8787"

set "STOPPED=0"
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":%PORT% " ^| findstr LISTENING') do (
    taskkill /f /pid %%p >nul 2>&1 && set "STOPPED=1"
)
if "%STOPPED%"=="1" (echo [OK] Stopped port %PORT%) else (echo [--] No running instance on port %PORT%)
exit /b 0
