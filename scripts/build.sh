#!/usr/bin/env bash
# ============================================================
#  x_ibmc Linux 打包脚本 (PyInstaller)
#  用法: ./build.sh
#  产物: dist/xibmc (单文件可执行)
# ============================================================
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."

echo "检查 PyInstaller..."
if ! python3 -m pip show pyinstaller >/dev/null 2>&1; then
    echo "正在安装 PyInstaller..."
    python3 -m pip install pyinstaller
fi

echo "正在打包 x_ibmc (Linux)..."

rm -rf build dist

python3 -m PyInstaller \
    --name xibmc \
    --onefile \
    --add-data "web-xibmc/dist:web-xibmc/dist" \
    --add-data "xibmc/catalog:xibmc/catalog" \
    --hidden-import uvicorn.logging \
    --hidden-import uvicorn.loops.auto \
    --hidden-import uvicorn.protocols.http.auto \
    --hidden-import uvicorn.protocols.websockets.auto \
    --hidden-import uvicorn.lifespan.on \
    xibmc/__main__.py

echo
echo "============================================"
echo "  打包完成！"
echo "  产物: dist/xibmc"
echo "  使用: ./xibmc --host 0.0.0.0 --port 8787"
echo "============================================"
