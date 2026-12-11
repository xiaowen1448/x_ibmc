@echo off
REM ============================================================
REM  x_ibmc frontend build (Windows)
REM
REM  Source lives in web-xibmc/. Its @vben/* dependencies are
REM  symlinked from node_modules into D:/xiaowen_1448/vue-vben-admin,
REM  so there is nothing to run inside that repo.
REM  Output: web-xibmc/dist (hash router + gzip, served by FastAPI)
REM ============================================================

setlocal
cd /d "%~dp0\.."

if not exist "web-xibmc\index.html" (
    echo [ERROR] web-xibmc source not found
    pause
    exit /b 1
)

where node >nul 2>&1
if errorlevel 1 (
    echo [ERROR] node not found, please install Node.js 20+
    pause
    exit /b 1
)

REM self-check: are the @vben/* symlinks still valid?
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0link-web-deps.ps1" -CheckOnly
if errorlevel 1 (
    echo [ERROR] web-xibmc\node_modules links are broken.
    echo          fix with: powershell -ExecutionPolicy Bypass -File scripts\link-web-deps.ps1
    pause
    exit /b 1
)

echo [..] building web-xibmc ...
pushd "web-xibmc"
node "..\..\vue-vben-admin\node_modules\vite\bin\vite.js" build --mode production
set "RC=%errorlevel%"
popd
if not "%RC%"=="0" (
    echo [ERROR] frontend build failed
    pause
    exit /b 1
)

if not exist "web-xibmc\dist\index.html" (
    echo [ERROR] build produced no dist\index.html
    pause
    exit /b 1
)

echo [OK] frontend built: %CD%\web-xibmc\dist

endlocal
