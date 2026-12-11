#!/usr/bin/env bash
# ============================================================
#  x_ibmc 启动（Linux / Windows-GitBash 通用，后台运行）
#  用法: ./run.sh              后台启动，日志写 logs/xibmc_<端口>.log
#        ./run.sh --foreground 前台运行（Ctrl+C 停止，方便看日志）
# ============================================================
set -e
cd "$(dirname "$0")"

# venv 布局：Linux/macOS 是 bin/，Windows 是 Scripts/
if [ -x ".venv/bin/python" ]; then VENV_PY=".venv/bin/python"
elif [ -x ".venv/Scripts/python.exe" ]; then VENV_PY=".venv/Scripts/python.exe"
else
    echo "[ERROR] 尚未安装，请先运行 ./install.sh"
    exit 1
fi

# ---------- 端口（xibmc.env 优先） ----------
PORT="${XIBMC_PORT:-8787}"
if [ -f "xibmc.env" ]; then
    _p=$(grep -E '^[[:space:]]*XIBMC_PORT=' xibmc.env | tail -n1 | cut -d= -f2- | tr -d '[:space:]')
    [ -n "$_p" ] && PORT="$_p"
fi

mkdir -p logs
LOG="logs/xibmc_${PORT}.log"
PIDFILE="logs/xibmc_${PORT}.pid"

# ---------- 停掉旧实例 ----------
# 用 Python + psutil 找监听端口的进程：ss/netstat/lsof 各平台行为差异太大，
# 而 psutil 本来就是运行依赖，Windows/Linux 一致。
kill_port() {
    "$VENV_PY" - "$PORT" <<'PY' || true
import sys
import psutil

port = int(sys.argv[1])
for conn in psutil.net_connections(kind="inet"):
    if not conn.laddr or conn.laddr.port != port:
        continue
    if conn.status not in ("LISTEN", "NONE"):
        continue
    pid = conn.pid
    if not pid or pid == psutil.Process().pid:
        continue
    try:
        psutil.Process(pid).terminate()
        print(f"[..] 已请求停止旧实例 PID {pid}")
    except Exception:
        pass
PY
}

if [ -f "$PIDFILE" ]; then
    _pid=$(cat "$PIDFILE" 2>/dev/null || true)
    if [ -n "$_pid" ] && kill -0 "$_pid" 2>/dev/null; then
        echo "[..] 停止旧实例 PID $_pid"
        kill "$_pid" 2>/dev/null || true
        sleep 1
    fi
    rm -f "$PIDFILE"
fi
kill_port

# ---------- 加载 xibmc.env ----------
if [ -f "xibmc.env" ]; then
    set -a; . ./xibmc.env; set +a
fi

if [ "${1:-}" = "--foreground" ]; then
    echo "前台运行：http://127.0.0.1:${PORT}/ （Ctrl+C 停止）"
    exec "$VENV_PY" -m xibmc --port "$PORT"
fi

echo "[..] 后台启动 ..."
nohup "$VENV_PY" -m xibmc --port "$PORT" >> "$LOG" 2>&1 &
echo $! > "$PIDFILE"

# ---------- 等待端口就绪（Python 探测，跨平台） ----------
for _ in $(seq 1 20); do
    sleep 1
    if "$VENV_PY" -c "
import socket, sys
s = socket.socket(); s.settimeout(1)
sys.exit(0 if s.connect_ex(('127.0.0.1', ${PORT})) == 0 else 1)
" 2>/dev/null; then
        echo
        echo "[OK] x_ibmc 已在后台运行"
        echo "      本机访问 : http://127.0.0.1:${PORT}/"
        echo "      日志     : $LOG"
        echo "      停止     : ./stop.sh"
        exit 0
    fi
done

echo "[ERROR] 20 秒内未起来，请查看 $LOG"
exit 1
