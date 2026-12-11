@echo off
REM ============================================================
REM  Setup SMB shares for Ubuntu PXE CIFS boot
REM  Must run as Administrator
REM ============================================================

setlocal

cd /d "%~dp0\.."

echo Creating SMB shares for PXE CIFS boot...
echo.

REM Delete existing shares (ignore errors)
net share ubuntu-server /DELETE >nul 2>&1
net share ubuntu-desktop /DELETE >nul 2>&1

REM Create shares with full access for Everyone
net share ubuntu-server="%CD%\data\pxe\cifs\ubuntu-server" /GRANT:Everyone,FULL /UNLIMITED
if errorlevel 1 (
    echo [ERROR] Failed to create ubuntu-server share
    echo Make sure you run this script as Administrator
    pause
    exit /b 1
)

net share ubuntu-desktop="%CD%\data\pxe\cifs\ubuntu-desktop" /GRANT:Everyone,FULL /UNLIMITED
if errorlevel 1 (
    echo [ERROR] Failed to create ubuntu-desktop share
    echo Make sure you run this script as Administrator
    pause
    exit /b 1
)

echo.
echo SMB shares created:
net share ubuntu-server
net share ubuntu-desktop

echo.
echo PXE menu will use:
echo   netboot=cifs nfsroot=//%COMPUTERNAME%/ubuntu-server
echo   netboot=cifs nfsroot=//%COMPUTERNAME%/ubuntu-desktop
echo.

endlocal
