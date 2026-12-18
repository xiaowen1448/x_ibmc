@echo off
REM ============================================================
REM  x_ibmc Windows build script (PyInstaller)
REM  Usage: build.bat
REM  Output: dist\xibmc.exe
REM ============================================================

setlocal
cd /d "%~dp0\.."

echo Checking PyInstaller...
python -m pip show pyinstaller >nul 2>&1
if errorlevel 1 (
    echo Installing PyInstaller...
    python -m pip install pyinstaller
)

echo Building x_ibmc (Windows)...

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

python -m PyInstaller ^
    --name xibmc ^
    --onefile ^
    --add-data "web-xibmc\dist;web-xibmc\dist" ^
    --add-data "xibmc\catalog;xibmc\catalog" ^
    --hidden-import uvicorn.logging ^
    --hidden-import uvicorn.loops.auto ^
    --hidden-import uvicorn.protocols.http.auto ^
    --hidden-import uvicorn.protocols.websockets.auto ^
    --hidden-import uvicorn.lifespan.on ^
    xibmc\__main__.py

if errorlevel 1 (
    echo [ERROR] Build failed
    pause
    exit /b 1
)

echo.
echo ============================================
echo  Build complete!
echo  Output: dist\xibmc.exe
echo  Usage:  xibmc.exe --host 0.0.0.0 --port 8787
echo ============================================

endlocal
