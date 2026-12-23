#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."

if [ -f xibmc.env ]; then
    set -a
    . ./xibmc.env
    set +a
fi
PORT="${1:-${XIBMC_PORT:-8787}}"
case "$PORT" in
    ''|*[!0-9]*) echo "[ERROR] Invalid port: $PORT" >&2; exit 1 ;;
esac

if [ -x .venv/bin/python ]; then
    VENV_PY=.venv/bin/python
elif [ -x .venv/Scripts/python.exe ]; then
    VENV_PY=.venv/Scripts/python.exe
else
    VENV_PY=""
fi

STOPPED=0
PIDFILE="logs/xibmc_${PORT}.pid"
if [ -f "$PIDFILE" ]; then
    pid=$(cat "$PIDFILE" 2>/dev/null || true)
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
        kill "$pid" 2>/dev/null || true
        STOPPED=1
    fi
    rm -f "$PIDFILE"
fi

if [ -n "$VENV_PY" ]; then
    "$VENV_PY" - "$PORT" <<'PY' || true
import sys
import psutil

port = int(sys.argv[1])
for conn in psutil.net_connections(kind="inet"):
    if not conn.laddr or conn.laddr.port != port:
        continue
    if conn.status not in ("LISTEN", "NONE"):
        continue
    if not conn.pid or conn.pid == psutil.Process().pid:
        continue
    try:
        psutil.Process(conn.pid).terminate()
        print(f"[OK] Stopped PID {conn.pid} on port {port}")
    except Exception:
        pass
PY
fi

if [ "$STOPPED" -eq 1 ]; then
    echo "[OK] Stop requested for port $PORT"
else
    echo "[--] No running instance on port $PORT"
fi
