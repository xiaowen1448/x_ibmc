#!/usr/bin/env bash
# ============================================================
#  x_ibmc 重启脚本 (Linux)
#  用法: ./restart.sh [端口] [主机]
# ============================================================
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PORT="${1:-${XIBMC_PORT:-8787}}"
HOST="${2:-${XIBMC_HOST:-127.0.0.1}}"

echo "正在重启 x_ibmc..."
"$SCRIPT_DIR/stop.sh" "$PORT"
sleep 2
"$SCRIPT_DIR/start.sh" "$PORT" "$HOST"
