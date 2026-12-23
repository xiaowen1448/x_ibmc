@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0\.."

set "FOREGROUND=0"
set "SKIP_INSTALL=0"
if /i "%~1"=="--foreground" set "FOREGROUND=1"
if /i "%~1"=="--skip-install" set "SKIP_INSTALL=1"

if exist "xibmc.env" (
    for /f "usebackq tokens=1,* delims==" %%a in ("xibmc.env") do (
        if /i "%%a"=="XIBMC_PORT" if not "%%b"=="" set "PORT=%%b"
        if /i "%%a"=="XIBMC_HOST" if not "%%b"=="" set "HOST=%%b"
    )
)
if not defined PORT set "PORT=8787"
if not defined HOST set "HOST=0.0.0.0"
echo %PORT%| findstr /r "^[0-9][0-9]*$" >nul || set "PORT=8787"

set "PYCMD="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "PYCMD=py -3"
if not defined PYCMD (
    for /f "delims=" %%p in ('where python 2^>nul') do if not defined PYCMD (
        echo %%p| findstr /i "WindowsApps" >nul || (
            "%%p" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
            if not errorlevel 1 set "PYCMD="%%p""
        )
    )
)
if not defined PYCMD (
    echo [ERROR] Python 3.10+ not found. Install Python and add it to PATH.
    exit /b 1
)

set "VENV_PY=.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    echo [..] Creating virtual environment...
    %PYCMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv. Install the Python venv component.
        exit /b 1
    )
)

if "%SKIP_INSTALL%"=="0" (
    echo [..] Installing Python dependencies...
    "%VENV_PY%" -m pip install --disable-pip-version-check -r requirements.txt
    if errorlevel 1 (
        echo [..] Retrying with the Tsinghua PyPI mirror...
        "%VENV_PY%" -m pip install --disable-pip-version-check -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
        if errorlevel 1 (
            echo [ERROR] Dependency installation failed.
            exit /b 1
        )
    )
)

if not exist "web-xibmc\dist\index.html" (
    echo [..] Frontend build not found. Building web-xibmc...
    call "%~dp0build-web.bat"
    if errorlevel 1 (
        echo [ERROR] Frontend build failed.
        exit /b 1
    )
)

if not exist "data" mkdir data
if not exist "logs" mkdir logs
if not exist "xibmc.env" (
    if exist ".env.example" copy /y ".env.example" "xibmc.env" >nul
    if not exist "xibmc.env" type nul > "xibmc.env"
)
findstr /b /c:"XIBMC_HOST=" "xibmc.env" >nul 2>&1 || >>"xibmc.env" echo XIBMC_HOST=%HOST%
findstr /b /c:"XIBMC_PORT=" "xibmc.env" >nul 2>&1 || >>"xibmc.env" echo XIBMC_PORT=%PORT%
if not exist "web-xibmc\dist\index.html" (
    echo [ERROR] web-xibmc\dist\index.html is missing.
    exit /b 1
)
findstr /b /c:"XIBMC_WEB_DIST=" "xibmc.env" >nul 2>&1 || >>"xibmc.env" echo XIBMC_WEB_DIST=%CD%\web-xibmc\dist

call "%~dp0stop.bat" %PORT% >nul 2>&1

if "%FOREGROUND%"=="1" (
    echo [OK] Starting in foreground: http://127.0.0.1:%PORT%/
    "%VENV_PY%" -m xibmc --host %HOST% --port %PORT%
    exit /b %errorlevel%
)

set "LOGFILE=logs\xibmc_%PORT%.log"
echo [..] Starting x_ibmc in background...
start "" /b cmd /c ""%VENV_PY%" -m xibmc --host %HOST% --port %PORT% >> "%LOGFILE%" 2>&1"

set /a retry=0
:wait_start
set /a retry+=1
ping -n 2 127.0.0.1 >nul
"%VENV_PY%" -c "import socket; s=socket.socket(); s.settimeout(1); raise SystemExit(0 if s.connect_ex(('127.0.0.1', %PORT%)) == 0 else 1)" >nul 2>&1
if errorlevel 1 (
    if !retry! lss 30 goto wait_start
    echo [ERROR] Service did not start within 30 seconds. See %LOGFILE%
    exit /b 1
)

echo [OK] x_ibmc is running.
echo      URL: http://127.0.0.1:%PORT%/
echo      Log: %LOGFILE%
echo      Stop: scripts\stop.bat %PORT%
exit /b 0
