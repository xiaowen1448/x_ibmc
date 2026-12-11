"""构建 Go PXE 引擎（netboot）二进制。

PXE 网络层（DHCP/ProxyDHCP、TFTP、HTTP Boot、SMB）由 Go 承担，源码是仓库里的
``_netboot_ref/``（上游 sky22333/netboot 快照，保持原样以便对比升级）。
本脚本只做一件事：``go build`` 出 ``bin/netboot[.exe]``，供
``xibmc/pxe_local/go_backend.py`` 托管。

用法::

    python tools_pxe/build_netboot.py            # 构建
    python tools_pxe/build_netboot.py --check    # 只检查环境与产物
    python tools_pxe/build_netboot.py --force    # 忽略缓存强制重建
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from xibmc import config  # noqa: E402


def which_go() -> str | None:
    return shutil.which("go")


def binary_name() -> str:
    return "netboot.exe" if os.name == "nt" else "netboot"


def run(cmd: list[str], cwd: Path) -> int:
    print(f"$ {' '.join(cmd)}   (cwd={cwd})")
    return subprocess.call(cmd, cwd=str(cwd))


def build(force: bool = False) -> int:
    src = config.GO_PXE_SRC
    if not (src / "go.mod").exists():
        print(f"[FAIL] Go 源码目录无效：{src}（缺少 go.mod）")
        return 2

    go = which_go()
    if not go:
        print("[FAIL] 未找到 go 命令，请先安装 Go 1.25+ 并加入 PATH")
        print("       https://go.dev/dl/")
        return 3

    out_dir = src / "bin"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / binary_name()

    if target.exists() and not force:
        newest = max(
            (p.stat().st_mtime for p in src.rglob("*.go")),
            default=0,
        )
        if target.stat().st_mtime >= newest:
            print(f"[OK] 已是最新：{target}")
            return 0

    # 裁剪产物：去掉符号表与 DWARF，PXE 引擎不需要在线调试
    ldflags = "-s -w"
    code = run(
        [
            go,
            "build",
            "-trimpath",
            "-ldflags",
            ldflags,
            "-o",
            str(target),
            "./cmd/pxe",
        ],
        cwd=src,
    )
    if code != 0:
        print("[FAIL] go build 失败")
        return code

    size_mb = target.stat().st_size / 1024 / 1024
    print(f"[OK] 构建完成：{target}（{size_mb:.1f} MB）")
    print(f"     配置项 XIBMC_GO_PXE_BIN 当前指向：{config.GO_PXE_BIN}")
    return 0


def check() -> int:
    ok = True
    go = which_go()
    print(f"go        : {go or '未安装'}")
    if not go:
        ok = False

    src = config.GO_PXE_SRC
    print(f"源码目录  : {src} {'(存在)' if (src / 'go.mod').exists() else '(无效)'}")
    if not (src / "go.mod").exists():
        ok = False

    target = config.GO_PXE_BIN
    print(f"二进制    : {target} {'(存在)' if target.exists() else '(缺失，需要构建)'}")
    if not target.exists():
        ok = False

    print(f"管理端口  : {config.GO_PXE_HOST}:{config.GO_PXE_PORT}")
    print(f"HTTP Boot : {config.GO_PXE_HOST}:{config.GO_PXE_HTTP_PORT}")
    print(f"数据目录  : {config.GO_PXE_DATA_DIR}")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 Go PXE 引擎（netboot）")
    parser.add_argument("--check", action="store_true", help="只检查环境与产物")
    parser.add_argument("--force", action="store_true", help="强制重建")
    args = parser.parse_args()

    if args.check:
        return check()
    code = build(force=args.force)
    if code == 0:
        print()
        print("下一步：在「PXE服务端 → PXE 服务」页把后端切换为 go，或调用")
        print("        POST /api/pxe-local/backend  {\"kind\": \"go\"}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
