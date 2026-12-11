#!/usr/bin/env bash
# ============================================================
#  x_ibmc 前端构建（Linux/macOS）
#  源码在 web-xibmc/，依赖通过 node_modules 符号链接指向
#  <repo>/../vue-vben-admin 的 packages/** 与 .pnpm 存储，
#  因此不需要在 vue-vben-admin 里执行 pnpm build:xibmc。
#  产物：web-xibmc/dist（hash 路由 + gzip，由 FastAPI 直接 serve）
# ============================================================
set -euo pipefail

cd "$(dirname "$0")/.."

if [ ! -f web-xibmc/index.html ]; then
  echo "[ERROR] web-xibmc source not found" >&2
  exit 1
fi

if ! command -v node >/dev/null 2>&1; then
  echo "[ERROR] node not found, please install Node.js 20+" >&2
  exit 1
fi

# 自检：@vben/* 符号链接是否还有效（缺失则报错并给出修复命令）
missing=0
for p in access common-ui constants hooks icons layouts locales plugins \
         preferences request stores styles types utils vite-config tsconfig; do
  if [ ! -e "web-xibmc/node_modules/@vben/$p/package.json" ]; then
    echo "[ERROR] broken link: web-xibmc/node_modules/@vben/$p" >&2
    missing=1
  fi
done
for p in vue ant-design-vue pinia vue-router dayjs vite; do
  if [ ! -e "web-xibmc/node_modules/$p/package.json" ]; then
    echo "[ERROR] broken link: web-xibmc/node_modules/$p" >&2
    missing=1
  fi
done
if [ ! -e "web-xibmc/node_modules/@vueuse/core/package.json" ]; then
  echo "[ERROR] broken link: web-xibmc/node_modules/@vueuse/core" >&2
  missing=1
fi
if [ "$missing" != "0" ]; then
  echo "         fix with: powershell -ExecutionPolicy Bypass -File scripts/link-web-deps.ps1" >&2
  exit 1
fi

echo "[..] building web-xibmc ..."
(
  cd web-xibmc
  node ../../vue-vben-admin/node_modules/vite/bin/vite.js build --mode production
)

if [ ! -f web-xibmc/dist/index.html ]; then
  echo "[ERROR] build produced no dist/index.html" >&2
  exit 1
fi

echo "[OK] frontend built: $(pwd)/web-xibmc/dist"
