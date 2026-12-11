#!/usr/bin/env bash
# ============================================================
#  x_ibmc 一键安装（Linux）
#  用法: ./install.sh           安装依赖并启动
#        ./install.sh --service  additionally 注册 systemd 开机自启（需要 root）
#  产物: .venv/ 虚拟环境、data/ 数据目录、logs/ 日志目录
# ============================================================
set -e
cd "$(dirname "$0")"

REGISTER_SERVICE=0
[ "${1:-}" = "--service" ] && REGISTER_SERVICE=1

echo "============================================"
echo "  x_ibmc 一键安装"
echo "============================================"

# ---------- 1. Python ----------
# 注意：不能只看 command -v —— Windows 上 python3 可能是 Microsoft Store 的
# 占位程序，一执行就失败。必须真的跑一次版本检查才算数。
PY=""
for candidate in python3 python python3.13 python3.12 python3.11 python3.10; do
    command -v "$candidate" >/dev/null 2>&1 || continue
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
        PY="$candidate"
        break
    fi
done
if [ -z "$PY" ]; then
    echo "[ERROR] 未找到可用的 Python 3.10+，请先安装并加入 PATH"
    echo "        Debian/Ubuntu: sudo apt install python3 python3-venv python3-pip"
    echo "        RHEL/Rocky   : sudo dnf install python3"
    echo "        Windows      : https://www.python.org/downloads/ （勾选 Add to PATH）"
    exit 1
fi
echo "[OK] Python $("$PY" --version 2>&1 | awk '{print $2}')"

# ---------- 2. 虚拟环境 ----------
# venv 布局：Linux/macOS 是 bin/，Windows 是 Scripts/（用 Git Bash 跑本脚本时）
venv_python() {
    if [ -x ".venv/bin/python" ]; then echo ".venv/bin/python"
    elif [ -x ".venv/Scripts/python.exe" ]; then echo ".venv/Scripts/python.exe"
    else echo ""
    fi
}

if [ -z "$(venv_python)" ]; then
    echo "[..] 创建虚拟环境 .venv"
    "$PY" -m venv .venv || {
        echo "[ERROR] 创建虚拟环境失败；Debian/Ubuntu 需要: sudo apt install python3-venv"
        exit 1
    }
fi
VENV_PY="$(venv_python)"
if [ -z "$VENV_PY" ]; then
    echo "[ERROR] 虚拟环境创建后仍找不到解释器"
    exit 1
fi
echo "[OK] 虚拟环境 .venv（$VENV_PY）"

# ---------- 3. 依赖 ----------
echo "[..] 安装依赖（首次需要几分钟，请勿中断）"
"$VENV_PY" -m pip install --disable-pip-version-check --upgrade pip >/dev/null 2>&1 || true

PIP_OK=0
if "$VENV_PY" -m pip install --disable-pip-version-check -r requirements.txt; then
    PIP_OK=1
else
    # 默认源失败时自动换清华源重试一次（国内网络常见）
    echo "[..] 默认 pip 源安装失败，改用清华源重试"
    if "$VENV_PY" -m pip install --disable-pip-version-check -r requirements.txt \
            -i https://pypi.tuna.tsinghua.edu.cn/simple; then
        PIP_OK=1
    fi
fi
if [ "$PIP_OK" != "1" ]; then
    echo "[ERROR] 依赖安装失败，请检查网络后重试"
    echo "        也可手工执行：$VENV_PY -m pip install -r requirements.txt"
    exit 1
fi
echo "[OK] 依赖安装完成"

# 可选依赖：失败不阻断
if [ -f "requirements-optional.txt" ]; then
    if "$VENV_PY" -m pip install --disable-pip-version-check -r requirements-optional.txt >/dev/null 2>&1; then
        echo "[OK] 可选依赖安装完成"
    else
        echo "[WARN] 可选依赖安装失败（不影响运行，IPMI 控制不可用）"
    fi
fi

# ---------- 4. 目录与配置 ----------
mkdir -p data logs
if [ ! -f "xibmc.env" ] && [ -f ".env.example" ]; then
    cp .env.example xibmc.env
    echo "[OK] 已生成配置文件 xibmc.env"
elif [ -f "xibmc.env" ]; then
    echo "[OK] 配置文件 xibmc.env 已存在，保留原内容不覆盖"
fi
[ -f "xibmc.env" ] || { : > xibmc.env; echo "[WARN] 包内缺少 .env.example，已生成空白 xibmc.env"; }

# 自动指向包内新版控制台 SPA。config.py 默认就读 web-xibmc/dist，
# 这里再显式写一份绝对路径，避免受启动目录影响。
if [ -f "web-xibmc/dist/index.html" ]; then
    if ! grep -qE '^[[:space:]]*XIBMC_WEB_DIST=' xibmc.env; then
        echo "XIBMC_WEB_DIST=$(pwd)/web-xibmc/dist" >> xibmc.env
        echo "[OK] 已启用新版控制台界面"
    fi
fi

# 本机访问地址写进配置，避免每次靠自动探测（多网卡机器容易选错）
grep -qE '^[[:space:]]*XIBMC_HOST=' xibmc.env || echo "XIBMC_HOST=0.0.0.0" >> xibmc.env

# ---------- 4b. 安装自检 ----------
echo "[..] 校验安装结果"
if "$VENV_PY" -c "import fastapi, uvicorn, paramiko, openpyxl, pycdlib; import xibmc.api.app" >/dev/null 2>&1; then
    echo "[OK] 自检通过，模块与依赖均可正常加载"
else
    echo "[WARN] 自检未通过，正在输出详细错误："
    "$VENV_PY" -c "import xibmc.api.app" || true
    echo "        服务可能无法启动，请把上面的报错反馈给维护人员。"
fi

# ---------- 5. systemd 自启（可选） ----------
if [ "$REGISTER_SERVICE" = "1" ]; then
    if [ "$(id -u)" != "0" ]; then
        echo "[WARN] 注册 systemd 需要 root，请用: sudo ./install.sh --service"
    else
        UNIT=/etc/systemd/system/xibmc.service
        cat > "$UNIT" <<EOF
[Unit]
Description=x_ibmc 批量带外服务器编排系统
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$(pwd)
ExecStart=$(pwd)/$VENV_PY -m xibmc --port \${XIBMC_PORT:-8787}
EnvironmentFile=-$(pwd)/xibmc.env
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
        # 注意：这两条命令必须分开，写成一行会被 systemctl 当成一条命令解析失败
        systemctl daemon-reload
        systemctl enable --now xibmc.service
        echo "[OK] 已注册并启动 systemd 服务 xibmc"
        echo "      查看状态: systemctl status xibmc"
        echo "      取消自启: systemctl disable --now xibmc"
    fi
fi

# ---------- 6. 启动 ----------
echo
echo "============================================"
echo "  安装完成，正在启动 ..."
echo "============================================"
./run.sh
