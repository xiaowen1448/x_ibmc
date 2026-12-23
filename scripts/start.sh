#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."

FOREGROUND=0
SKIP_INSTALL=0
for arg in "$@"; do
    case "$arg" in
        --foreground) FOREGROUND=1 ;;
        --skip-install) SKIP_INSTALL=1 ;;
        *) echo "[ERROR] Unknown argument: $arg" >&2; exit 1 ;;
    esac
done

if [ -f xibmc.env ]; then
    set -a
    . ./xibmc.env
    set +a
fi
PORT="${XIBMC_PORT:-8787}"
HOST="${XIBMC_HOST:-0.0.0.0}"
case "$PORT" in
    ''|*[!0-9]*) echo "[ERROR] Invalid XIBMC_PORT: $PORT" >&2; exit 1 ;;
esac

PY=""
for candidate in python3 python python3.13 python3.12 python3.11 python3.10; do
    command -v "$candidate" >/dev/null 2>&1 || continue
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
        PY="$candidate"
        break
    fi
done
if [ -z "$PY" ]; then
    echo "[ERROR] Python 3.10+ not found." >&2
    exit 1
fi

if [ -x .venv/bin/python ]; then
    VENV_PY=.venv/bin/python
elif [ -x .venv/Scripts/python.exe ]; then
    VENV_PY=.venv/Scripts/python.exe
else
    echo "[..] Creating virtual environment..."
    "$PY" -m venv .venv
    VENV_PY=.venv/bin/python
fi

if [ "$SKIP_INSTALL" -eq 0 ]; then
    echo "[..] Installing Python dependencies..."
    if ! "$VENV_PY" -m pip install --disable-pip-version-check -r requirements.txt; then
        echo "[..] Retrying with the Tsinghua PyPI mirror..."
        "$VENV_PY" -m pip install --disable-pip-version-check -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
    fi
fi

if [ ! -f web-xibmc/dist/index.html ]; then
    echo "[..] Frontend build not found. Building web-xibmc..."
    "$SCRIPT_DIR/build-web.sh"
fi

mkdir -p data logs
if [ ! -f xibmc.env ]; then
    if [ -f .env.example ]; then cp .env.example xibmc.env; else : > xibmc.env; fi
fi
grep -qE '^[[:space:]]*XIBMC_HOST=' xibmc.env || echo "XIBMC_HOST=$HOST" >> xibmc.env
grep -qE '^[[:space:]]*XIBMC_PORT=' xibmc.env || echo "XIBMC_PORT=$PORT" >> xibmc.env
if [ ! -f web-xibmc/dist/index.html ]; then
    echo "[ERROR] web-xibmc/dist/index.html is missing." >&2
    exit 1
fi
grep -qE '^[[:space:]]*XIBMC_WEB_DIST=' xibmc.env || echo "XIBMC_WEB_DIST=$(pwd)/web-xibmc/dist" >> xibmc.env

set -a
. ./xibmc.env
set +a
PORT="${XIBMC_PORT:-8787}"
HOST="${XIBMC_HOST:-0.0.0.0}"

"$SCRIPT_DIR/stop.sh" "$PORT" >/dev/null 2>&1 || true

if [ "$FOREGROUND" -eq 1 ]; then
    echo "[OK] Starting in foreground: http://127.0.0.1:$PORT/"
    exec "$VENV_PY" -m xibmc --host "$HOST" --port "$PORT"
fi

LOG="logs/xibmc_${PORT}.log"
PIDFILE="logs/xibmc_${PORT}.pid"
echo "[..] Starting x_ibmc in background..."
nohup "$VENV_PY" -m xibmc --host "$HOST" --port "$PORT" >> "$LOG" 2>&1 &
echo $! > "$PIDFILE"

for _ in $(seq 1 30); do
    sleep 1
    if "$VENV_PY" -c "import socket,sys; s=socket.socket(); s.settimeout(1); sys.exit(0 if s.connect_ex(('127.0.0.1', int(sys.argv[1]))) == 0 else 1)" "$PORT" >/dev/null 2>&1; then
        echo "[OK] x_ibmc is running."
        echo "      URL: http://127.0.0.1:$PORT/"
        echo "      Log: $LOG"
        echo "      Stop: scripts/stop.sh $PORT"
        exit 0
    fi
done

echo "[ERROR] Service did not start within 30 seconds. See $LOG" >&2
exit 1
