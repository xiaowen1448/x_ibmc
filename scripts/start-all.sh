#!/usr/bin/env bash
# ============================================================
#  x_ibmc one-key start (Linux)
#
#  Checks prerequisites, optionally builds what is missing,
#  then starts the console in the background.
#
#  Usage:
#    ./start-all.sh                    check + start (no build)
#    ./start-all.sh --build-frontend   build the web-xibmc SPA first
#    ./start-all.sh --build-go         build the Go PXE engine first
#    ./start-all.sh --build-all        build both first
#    ./start-all.sh --foreground       run in this shell (Ctrl+C stops)
#
#  Env: XIBMC_PORT / XIBMC_HOST / XIBMC_WEB_DIST / XIBMC_GO_PXE_BIN
#  Logs: logs/xibmc_{port}.log
# ============================================================
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"

BUILD_FRONTEND=0
BUILD_GO=0
FOREGROUND=0

while [ $# -gt 0 ]; do
    case "$1" in
        --build-frontend) BUILD_FRONTEND=1 ;;
        --build-go)       BUILD_GO=1 ;;
        --build-all)      BUILD_FRONTEND=1; BUILD_GO=1 ;;
        --foreground)     FOREGROUND=1 ;;
        -h|--help)
            sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *) echo "[WARN] unknown option: $1" ;;
    esac
    shift
done

PORT="${XIBMC_PORT:-8787}"
HOST="${XIBMC_HOST:-127.0.0.1}"
WEB_DIST="$PROJECT_ROOT/web-xibmc/dist"

echo "============================================"
echo "  x_ibmc one-key start"
echo "============================================"

# ---------- 1. Python ----------
PYTHON=""
if command -v python3 >/dev/null 2>&1; then PYTHON="python3"
elif command -v python >/dev/null 2>&1; then PYTHON="python"
else
    echo "[ERROR] python3 / python not found, please install Python 3.10+"
    exit 1
fi
echo "[OK] $PYTHON"

# ---------- 2. Frontend dist ----------
if [ -z "${XIBMC_WEB_DIST:-}" ] && [ -f "$WEB_DIST/index.html" ]; then
    export XIBMC_WEB_DIST="$WEB_DIST"
fi
if [ -z "${XIBMC_WEB_DIST:-}" ]; then
    echo "[ERROR] frontend dist not found:"
    echo "          $WEB_DIST"
    echo "          build it first: ./scripts/build-web.sh"
    exit 1
fi
echo "[OK] frontend dist: $XIBMC_WEB_DIST"

# ---------- 3. Go PXE engine ----------
if [ -z "${XIBMC_GO_PXE_BIN:-}" ]; then
    export XIBMC_GO_PXE_BIN="$PROJECT_ROOT/_netboot_ref/bin/netboot"
fi
if [ -x "$XIBMC_GO_PXE_BIN" ]; then
    echo "[OK] Go PXE engine: $XIBMC_GO_PXE_BIN"
else
    echo "[WARN] Go PXE engine binary missing: $XIBMC_GO_PXE_BIN"
    echo "          PXE network services will not be available until you run:"
    echo "            python tools_pxe/build_netboot.py"
fi

# ---------- 4. Optional builds ----------
if [ "$BUILD_FRONTEND" = "1" ]; then
    echo "[..] building frontend (scripts/build-web.sh)..."
    "$PROJECT_ROOT/scripts/build-web.sh" || { echo "[ERROR] frontend build failed"; exit 1; }
    export XIBMC_WEB_DIST="$WEB_DIST"
    echo "[OK] frontend built"
fi

if [ "$BUILD_GO" = "1" ]; then
    echo "[..] building Go PXE engine..."
    "$PYTHON" tools_pxe/build_netboot.py || { echo "[ERROR] Go build failed"; exit 1; }
    echo "[OK] Go PXE engine built"
fi

# ---------- 5. Stop anything already running ----------
echo "[..] stopping any previous instance..."
"$SCRIPT_DIR/stop.sh" "$PORT" >/dev/null 2>&1 || true

# ---------- 6. Start ----------
mkdir -p logs
export XIBMC_DATA_DIR="${XIBMC_DATA_DIR:-$PROJECT_ROOT/data}"

echo
echo "  Listen : $HOST:$PORT"
echo "  UI     : $XIBMC_WEB_DIST"
echo "  Log    : logs/xibmc_${PORT}.log"
echo "============================================"
echo

if [ "$FOREGROUND" = "1" ]; then
    exec "$PYTHON" -m xibmc --host "$HOST" --port "$PORT" 2>&1 | tee "logs/xibmc_${PORT}.log"
fi

nohup "$PYTHON" -m xibmc --host "$HOST" --port "$PORT" >> "logs/xibmc_${PORT}.log" 2>&1 &
PID=$!
echo "$PID" > "logs/xibmc_${PORT}.pid"

for _ in $(seq 1 20); do
    if ! kill -0 "$PID" 2>/dev/null; then
        echo "[ERROR] service did not start, check logs/xibmc_${PORT}.log"
        rm -f "logs/xibmc_${PORT}.pid"
        exit 1
    fi
    if (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then
        exec 3>&- 2>/dev/null
        break
    fi
    sleep 1
done

echo "[OK] x_ibmc is running in the background (PID $PID)"
echo "     http://127.0.0.1:$PORT/"
echo "     stop with: scripts/stop.sh $PORT"
