@echo off
REM ============================================================
REM  x_ibmc 一键安装（Windows）
REM  用法: install.bat              安装配置环境并启动
REM        install.bat --no-start   只安装配置，不启动
REM        install.bat service      安装并注册开机自启（计划任务）
REM
REM  产物: .venv\ 虚拟环境、xibmc.env 配置、data\ 数据、logs\ 日志
REM
REM  注意：本文件由 scripts\package.py 打包时转成 cp936(GBK) + CRLF 输出。
REM  cmd.exe 按当前代码页逐字节解析批处理，若保持 UTF-8 会导致中文注释
REM  字节错位、整份脚本被截断成碎片执行（'al'、'thon' 不是内部或外部命令）。
REM  源文件请勿手工另存为 UTF-8 with BOM 以外的编码后直接放进分发包。
REM ============================================================
setlocal EnableDelayedExpansion
cd /d "%~dp0"

set "REGISTER_SERVICE=0"
set "DO_START=1"
if /i "%~1"=="service" set "REGISTER_SERVICE=1"
if /i "%~1"=="--no-start" set "DO_START=0"
if /i "%~2"=="--no-start" set "DO_START=0"

echo ============================================
echo   x_ibmc 一键安装
echo ============================================

REM ---------- 1. 定位可用的 Python 3.10+ ----------
REM 不能只看 where 有没有结果：WindowsApps\python.exe 是 Microsoft Store 的
REM 占位 stub，执行即失败。必须真的跑一次版本检查才算数。
set "PYCMD="
set "PYVER="

py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (set "PYCMD=py -3") else (set "PYCMD=")

if not defined PYCMD (
    for /f "delims=" %%p in ('where python 2^>nul') do if not defined PYCMD (
        echo %%p | findstr /i "WindowsApps" >nul || (
            "%%p" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
            if not errorlevel 1 set "PYCMD="%%p""
        )
    )
)
if not defined PYCMD (
    for /f "delims=" %%p in ('where python3 2^>nul') do if not defined PYCMD (
        echo %%p | findstr /i "WindowsApps" >nul || (
            "%%p" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
            if not errorlevel 1 set "PYCMD="%%p""
        )
    )
)

if not defined PYCMD (
    echo [ERROR] 未找到可用的 Python 3.10 或更高版本
    echo         请到 https://www.python.org/downloads/ 安装，
    echo         安装时务必勾选 "Add python.exe to PATH"
    echo         安装后重新打开本窗口再运行 install.bat
    pause
    exit /b 1
)
REM 取版本号必须用 usebackq + 反引号：PYCMD 可能是带引号的完整路径，
REM 放进 for /f 的单引号里再嵌双引号与方括号（如 print(...[0])）会让 cmd 解析崩，
REM 实测报 "此时不应有 [0]))。" 且版本号为空。改用 --version 取第二个词最稳
REM （Python 3.4+ 的 --version 输出走 stdout，无需 2>&1 重定向）。
set "PYVER=unknown"
for /f "usebackq tokens=2" %%v in (`%PYCMD% --version`) do set "PYVER=%%v"
echo [OK] Python %PYVER%  ^(%PYCMD%^)

REM ---------- 2. 虚拟环境 ----------
set "VENV_PY=.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    echo [..] 创建虚拟环境 .venv
    %PYCMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] 创建虚拟环境失败。
        echo         若提示 No module named venv，请重装 Python 并勾选 tcl/tk 与 pip 组件。
        pause
        exit /b 1
    )
)
if not exist "%VENV_PY%" (
    echo [ERROR] 虚拟环境已创建但找不到 %VENV_PY%
    pause
    exit /b 1
)
echo [OK] 虚拟环境 .venv

REM ---------- 3. 依赖 ----------
echo [..] 安装依赖（首次需要几分钟，请勿关闭窗口）
"%VENV_PY%" -m pip install --disable-pip-version-check --upgrade pip >nul 2>&1

set "PIP_OK=0"
"%VENV_PY%" -m pip install --disable-pip-version-check -r requirements.txt
if not errorlevel 1 set "PIP_OK=1"

REM 默认源失败时自动换清华源重试一次（国内网络常见）
if "%PIP_OK%"=="0" (
    echo [..] 默认 pip 源安装失败，改用清华源重试
    "%VENV_PY%" -m pip install --disable-pip-version-check -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
    if not errorlevel 1 set "PIP_OK=1"
)
if "%PIP_OK%"=="0" (
    echo [ERROR] 依赖安装失败，请检查网络后重试
    echo         也可手工执行：.venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)
echo [OK] 依赖安装完成

REM 可选依赖：装上多一项能力，失败不阻断
if exist "requirements-optional.txt" (
    "%VENV_PY%" -m pip install --disable-pip-version-check -r requirements-optional.txt >nul 2>&1
    if errorlevel 1 (
        echo [WARN] 可选依赖安装失败（不影响运行，仅 IPMI 电源控制不可用）
    ) else (
        echo [OK] 可选依赖安装完成
    )
)

REM ---------- 4. 目录与配置 ----------
if not exist "data" mkdir data
if not exist "logs" mkdir logs

if not exist "xibmc.env" (
    if exist ".env.example" (
        copy /y ".env.example" "xibmc.env" >nul
        echo [OK] 已生成配置文件 xibmc.env
    ) else (
        type nul > "xibmc.env"
        echo [WARN] 包内缺少 .env.example，已生成空白 xibmc.env
    )
) else (
    echo [OK] 配置文件 xibmc.env 已存在，保留原内容不覆盖
)

REM 自动指向包内新版控制台 SPA。config.py 默认就读 web-xibmc\dist，
REM 这里再显式写一份绝对路径。追加在末尾，后值覆盖前值。
if exist "web-xibmc\dist\index.html" (
    findstr /b /c:"XIBMC_WEB_DIST=" "xibmc.env" >nul 2>&1
    if errorlevel 1 (
        >>"xibmc.env" echo XIBMC_WEB_DIST=%~dp0web-xibmc\dist
        echo [OK] 已启用新版控制台界面
    )
)

REM 本机访问地址写进配置，避免每次靠自动探测（多网卡机器容易选错）
findstr /b /c:"XIBMC_HOST=" "xibmc.env" >nul 2>&1
if errorlevel 1 >>"xibmc.env" echo XIBMC_HOST=0.0.0.0

REM ---------- 5. 安装自检 ----------
echo [..] 校验安装结果
"%VENV_PY%" -c "import fastapi, uvicorn, paramiko, openpyxl, pycdlib; import xibmc.api.app; print('OK')" >nul 2>&1
if errorlevel 1 (
    echo [WARN] 自检未通过，正在输出详细错误：
    "%VENV_PY%" -c "import xibmc.api.app"
    echo.
    echo         服务可能无法启动，请把上面的报错反馈给维护人员。
) else (
    echo [OK] 自检通过，模块与依赖均可正常加载
)

REM ---------- 6. 开机自启（可选） ----------
if "%REGISTER_SERVICE%"=="1" (
    echo [..] 注册开机自启（计划任务 XibmcConsole）
    schtasks /create /tn "XibmcConsole" /tr "\"%~dp0run-hidden.vbs\"" /sc onlogon /rl highest /f >nul 2>&1
    if errorlevel 1 (
        echo [WARN] 注册计划任务失败（通常需要管理员权限），可手工运行 run.bat
    ) else (
        echo [OK] 已注册开机自启；取消: schtasks /delete /tn "XibmcConsole" /f
    )
)

REM ---------- 7. 启动 ----------
echo.
echo ============================================
if "%DO_START%"=="1" (
    echo   安装完成，正在启动 ...
    echo ============================================
    call "%~dp0run.bat"
) else (
    echo   安装完成（未启动）
    echo ============================================
    echo   启动 : run.bat          停止 : stop.bat
    echo   配置 : xibmc.env        日志 : logs\
)

endlocal
