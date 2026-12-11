#!/usr/bin/env bash
# ============================================================
#  x_ibmc 停止（Linux / Windows-GitBash 通用）
# ============================================================
cd "$(dirname "$0")"

PORT="${XIBMC_PORT:-8787}"
if [ -f "xibmc.env" ]; then
    _p=$(grep -E '^[[:space:]]*XIBMC_PORT=' xibmc.env | tail -n1 | cut -d= -f2- | tr -d '[:space:]')
    [ -n "$_p" ] && PORT="$_p"
fi

if [ -x ".venv/bin/python" ]; then VENV_PY=".venv/bin/python"
elif [ -x ".venv/Scripts/python.exe" ]; then VENV_PY=".venv/Scripts/python.exe"
else VENV_PY=""
fi

PIDFILE="logs/xibmc_${PORT}.pid"
STOPPED=0

if [ -f "$PIDFILE" ]; then
    pid=$(cat "$PIDFILE" 2>/dev/null || true)
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
        echo "停止 x_ibmc PID $pid"
        kill "$pid" 2>/dev/null || true
        STOPPED=1
    fi
    rm -f "$PIDFILE"
fi

# 按端口兜底（主进程退出会带走 Go 引擎子进程，这里再兜一次）
if [ -n "$VENV_PY" ]; then
    "$VENV_PY" - "$PORT" <<'PY' || true
import sys
import psutil

port = int(sys.argv[1])
for conn in psutil.net_connections(kind="inet"):
    if not conn.laddr or conn.laddr.port != port:
        continue
    pid = conn.pid
    if not pid:
        continue
    try:
        psutil.Process(pid).terminate()
        print(f"停止占用端口 {port} 的进程 {pid}")
    except Exception:
        pass
PY
fi
pkill -f '_netboot_ref/bin/netboot' 2>/dev/null && STOPPED=1

if [ "$STOPPED" = "1" ]; then echo "[OK] 已停止"; else echo "[--] 没有在运行的实例"; fi
exit 0
