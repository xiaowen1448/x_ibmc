#!/usr/bin/env bash
# ============================================================
#  x_ibmc 启动脚本 (Linux)
#  用法: ./start.sh [端口] [主机]
#  示例: ./start.sh 8787 0.0.0.0
#  环境变量 XIBMC_PORT / XIBMC_HOST 优先级高于参数
# ============================================================
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."

# 端口：参数1 > 环境变量 > 默认 8787
PORT="${1:-${XIBMC_PORT:-8787}}"
# 主机：参数2 > 环境变量 > 默认 127.0.0.1
HOST="${2:-${XIBMC_HOST:-127.0.0.1}}"

# 数据目录
export XIBMC_DATA_DIR="${XIBMC_DATA_DIR:-$(pwd)/data}"

# 前端产物：默认用本项目 web-xibmc/dist（Vue3 SPA），
# 可用 XIBMC_WEB_DIST 指向自定义产物。
if [ -z "${XIBMC_WEB_DIST:-}" ]; then
    for candidate in \
        "${XIBMC_WEB_DIST_CANDIDATE:-}" \
        "$(pwd)/web-xibmc/dist"; do
        if [ -n "$candidate" ] && [ -f "$candidate/index.html" ]; then
            export XIBMC_WEB_DIST="$candidate"
            break
        fi
    done
fi

# 检查端口是否被占用
if ss -ltn 2>/dev/null | grep -q ":$PORT " || netstat -ltn 2>/dev/null | grep -q ":$PORT "; then
    echo "[警告] 端口 $PORT 已被占用，正在停止旧进程..."
    "$SCRIPT_DIR/stop.sh" "$PORT"
    sleep 2
fi

# 检查 Python / python3
PYTHON=""
if command -v python3 >/dev/null 2>&1; then
    PYTHON="python3"
elif command -v python >/dev/null 2>&1; then
    PYTHON="python"
else
    echo "[错误] 未找到 python3 或 python，请先安装 Python 3.10+"
    exit 1
fi

# 确保日志目录存在
mkdir -p logs

echo "============================================"
echo "  x_ibmc 批量带外控制台"
echo "  地址: http://$HOST:$PORT/"
echo "  数据目录: $XIBMC_DATA_DIR"
echo "  前端产物: ${XIBMC_WEB_DIST:-web-xibmc/dist}"
echo "============================================"
echo

# 前台启动（Ctrl+C 停止）
exec $PYTHON -m xibmc --host "$HOST" --port "$PORT" 2>&1 | tee "logs/xibmc_${PORT}.log"
