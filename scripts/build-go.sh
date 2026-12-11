#!/usr/bin/env bash
# 构建 Go PXE 引擎（netboot）。说明见 scripts/build-go.bat。
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3 tools_pxe/build_netboot.py "$@"
