#!/usr/bin/env bash
# ============================================================
#  x_ibmc 停止脚本 (Linux)
#  用法: ./stop.sh [端口]
#  默认端口 8787，可通过环境变量 XIBMC_PORT 或参数指定
#
#  停止顺序：
#    1. 监听 %PORT% 的 FastAPI 控制台
#    2. Go PXE 引擎（netboot）子进程
#  第 2 步必要：kill -9 控制台不会走优雅停机，netboot 会变成
#  孤儿进程继续占用 67/69/4011/8788，下次启动报端口占用。
# ============================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."

PORT="${1:-${XIBMC_PORT:-8787}}"

PYTHON=""
if command -v python3 >/dev/null 2>&1; then PYTHON="python3"
elif command -v python >/dev/null 2>&1; then PYTHON="python"
else
    echo "[错误] 未找到 python3 或 python"
    exit 1
fi

echo "正在停止 x_ibmc (端口 $PORT)..."

# 通过端口查找 PID
PID=""
if command -v ss >/dev/null 2>&1; then
    PID=$(ss -ltnp 2>/dev/null | grep ":$PORT " | grep -oP 'pid=\K[0-9]+' | head -1)
fi
if [ -z "$PID" ] && command -v lsof >/dev/null 2>&1; then
    PID=$(lsof -ti tcp:"$PORT" 2>/dev/null | head -1)
fi
if [ -z "$PID" ] && command -v fuser >/dev/null 2>&1; then
    PID=$(fuser "$PORT/tcp" 2>/dev/null | head -1)
fi

if [ -n "$PID" ]; then
    # 优雅停止，等待 5 秒后强制
    kill "$PID" 2>/dev/null
    for _ in 1 2 3 4 5; do
        if ! kill -0 "$PID" 2>/dev/null; then
            echo "已停止进程 $PID"
            break
        fi
        sleep 1
    done
    if kill -0 "$PID" 2>/dev/null; then
        echo "进程未响应，强制终止..."
        kill -9 "$PID" 2>/dev/null
        echo "已强制停止进程 $PID"
    fi
else
    echo "未找到监听端口 $PORT 的进程"
fi

echo "正在停止 Go PXE 引擎 (netboot)..."
$PYTHON tools_pxe/stop_go_engine.py
