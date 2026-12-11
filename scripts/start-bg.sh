#!/usr/bin/env bash
# ============================================================
#  x_ibmc 后台启动 (Linux, nohup)
#  用法: ./start-bg.sh [端口] [主机]
#  日志写入 logs/xibmc_{端口}.log，PID 写入 logs/xibmc_{端口}.pid
# ============================================================
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."

PORT="${1:-${XIBMC_PORT:-8787}}"
HOST="${2:-${XIBMC_HOST:-127.0.0.1}}"
export XIBMC_DATA_DIR="${XIBMC_DATA_DIR:-$(pwd)/data}"

mkdir -p logs
LOG="logs/xibmc_${PORT}.log"
PIDFILE="logs/xibmc_${PORT}.pid"

# 检查 Python
PYTHON=""
if command -v python3 >/dev/null 2>&1; then PYTHON="python3"
elif command -v python >/dev/null 2>&1; then PYTHON="python"
else
    echo "[错误] 未找到 python3"
    exit 1
fi

# 端口占用检测
if ss -ltn 2>/dev/null | grep -q ":$PORT " || netstat -ltn 2>/dev/null | grep -q ":$PORT "; then
    echo "[警告] 端口 $PORT 已被占用，正在停止旧进程..."
    "$SCRIPT_DIR/stop.sh" "$PORT"
    sleep 2
fi

echo "x_ibmc 后台启动中... 地址: http://$HOST:$PORT/"
echo "日志: $LOG"
echo "PID: $PIDFILE"

nohup $PYTHON -m xibmc --host "$HOST" --port "$PORT" >> "$LOG" 2>&1 &
echo $! > "$PIDFILE"

sleep 3
if kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    echo "[成功] x_ibmc 已在后台运行 (PID $(cat "$PIDFILE"))"
else
    echo "[失败] 启动失败，请查看日志: $LOG"
    rm -f "$PIDFILE"
    exit 1
fi
