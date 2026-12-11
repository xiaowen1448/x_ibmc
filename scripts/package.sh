#!/usr/bin/env bash
# ============================================================
#  x_ibmc 打包入口（Linux）
#  用法: ./package.sh [--build-web] [--build-go] [--with-tools] [--skip-zip]
#  产物: dist-package/x_ibmc-<版本>-linux-<架构>.zip
# ============================================================
set -e
cd "$(dirname "${BASH_SOURCE[0]}")/.."

PY=""
for candidate in python3 python python3.13 python3.12 python3.11 python3.10; do
    if command -v "$candidate" >/dev/null 2>&1; then PY="$candidate"; break; fi
done
if [ -z "$PY" ]; then
    echo "[ERROR] 未找到 python3，请先安装 Python 3.10+"
    exit 1
fi

"$PY" "$(dirname "${BASH_SOURCE[0]}")/package.py" "$@"
