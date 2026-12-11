@echo off
REM ============================================================
REM  x_ibmc 打包入口（Windows）
REM  用法: package.bat [--build-web] [--build-go] [--with-tools] [--skip-zip]
REM  产物: dist-package\x_ibmc-<版本>-win-<架构>.zip
REM ============================================================
setlocal
cd /d "%~dp0\.."

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] 未找到 python，请先安装 Python 3.10+
    pause
    exit /b 1
)

python "%~dp0package.py" %*
if errorlevel 1 (
    echo.
    echo [ERROR] 打包失败
    pause
    exit /b 1
)
echo.
pause
endlocal
