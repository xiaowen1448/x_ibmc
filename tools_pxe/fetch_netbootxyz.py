#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""获取 netboot.xyz 产物（引导固件 + 上游菜单集）到 ``data/pxe/netbootxyz/``。

背景：PXE 服务端的第一阶段固件用官方 iPXE 二进制（``pxe_local/bootfiles.py``
负责下载），而 netboot.xyz 的价值在**上游菜单集**（live 镜像、工具盘、
Windows/ESXi 入口）与**它自家的引导固件**。本工具把这些产物取到本地：

- ``menus.tar.gz``——上游构建好的菜单集（``menu.ipxe`` + 各发行版 ``*.ipxe``），
  解包到 ``menus/``；服务端可以把它当"内网上游菜单" chain 过去，
  内网没有外网出口的机器也能用 live 镜像 / 工具盘；
- ``netboot.xyz.efi`` / ``netboot.xyz-snponly.efi`` / ``netboot.xyz-undionly.kpxe``
  / ``netboot.xyz-arm64.efi``——netboot.xyz 自家构建的引导固件；
- ``netboot.xyz-sha256-checksums.txt``——官方校验和，下载后逐件核对。

用法::

    python tools_pxe/fetch_netbootxyz.py                 # 取全部（固件+菜单）
    python tools_pxe/fetch_netbootxyz.py --only menus    # 只要菜单集
    python tools_pxe/fetch_netbootxyz.py --list          # 只看本地就绪状态
    python tools_pxe/fetch_netbootxyz.py --version 3.0.3 --dest D:/somewhere

不需要外网时也可以只用本地已有的 iPXE 二进制：菜单由
``xibmc/pxe_local/nbx_menu.py`` 现场生成，与这里的产物相互独立。
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import tarfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

# 让脚本能直接以 ``python tools_pxe/fetch_netbootxyz.py`` 运行
BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

DEFAULT_VERSION = "3.0.3"
RELEASE_URL = ("https://github.com/netbootxyz/netboot.xyz/releases/download/"
               "{version}/{name}")
#: 备用地址（GitHub 不通时可用镜像/代理），命令行 --base 覆盖
DEFAULT_BASE = RELEASE_URL

#: 引导固件：name → 用途说明
BOOTLOADERS: dict[str, str] = {
    "netboot.xyz.efi": "UEFI x64（通用，含 iPXE 命令行）",
    "netboot.xyz-snponly.efi": "UEFI x64（SNP only，服务器常用）",
    "netboot.xyz-undionly.kpxe": "BIOS UNDI",
    "netboot.xyz-arm64.efi": "UEFI arm64",
}
MENUS_ARCHIVE = "menus.tar.gz"
CHECKSUMS = "netboot.xyz-sha256-checksums.txt"


def default_dest() -> Path:
    """默认落地目录：``data/pxe/netbootxyz``（与 config.NETBOOTXYZ_DIR 一致）。"""
    try:
        from xibmc import config
        return Path(config.NETBOOTXYZ_DIR)
    except Exception:  # noqa: BLE001 - 拿不到配置时用项目内默认路径
        return BASE_DIR / "data" / "pxe" / "netbootxyz"


def _download(url: str, timeout: float = 120.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "x_ibmc/netbootxyz-fetch"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return resp.read()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_checksums(data: bytes) -> dict[str, str]:
    """解析 ``<sha256>  <name>`` 形式的校验和文件。"""
    out: dict[str, str] = {}
    for line in data.decode("utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) == 2 and len(parts[0]) == 64:
            out[parts[1].lstrip("*")] = parts[0].lower()
    return out


def _extract_menus(archive: bytes, dest: Path) -> list[str]:
    """解包菜单集到 ``<dest>/menus/``，返回解出的文件清单（相对路径）。"""
    menus_dir = dest / "menus"
    menus_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            # 只接受普通文件，且路径不得越界
            target = (menus_dir / member.name).resolve()
            if not str(target).startswith(str(menus_dir.resolve())):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as src:  # type: ignore[union-attr]
                if src is None:
                    continue
                target.write_bytes(src.read())
            written.append(str(target.relative_to(dest)))
    return written


def fetch(version: str = DEFAULT_VERSION, dest: Optional[Path] = None,
          only: str = "all", base: str = "", verify: bool = True,
          timeout: float = 300.0, log=print) -> dict[str, Any]:
    """下载（并按需校验）netboot.xyz 产物，返回报告 dict。

    ``only``: ``all`` | ``boot`` | ``menus``
    """
    dest = Path(dest or default_dest())
    dest.mkdir(parents=True, exist_ok=True)
    base = (base or DEFAULT_BASE)
    report: dict[str, Any] = {"version": version, "dest": str(dest),
                              "files": [], "menus": [], "errors": []}

    want_boot = only in ("all", "boot")
    want_menus = only in ("all", "menus")

    checksums: dict[str, str] = {}
    if verify:
        try:
            data = _download(base.format(version=version, name=CHECKSUMS), timeout)
            checksums = _load_checksums(data)
            (dest / CHECKSUMS).write_bytes(data)
            log(f"已获取校验和：{len(checksums)} 项")
        except Exception as exc:  # noqa: BLE001 - 校验和取不到不阻断
            report["errors"].append(f"checksums: {exc}")
            log(f"警告：取不到校验和文件（{exc}），跳过 SHA256 校验")

    def _save(name: str, data: bytes) -> None:
        if verify and name in checksums:
            got = _sha256(data)
            if got != checksums[name]:
                raise ValueError(f"{name} SHA256 不匹配（期望 {checksums[name]}，"
                                 f"实际 {got}）")
        (dest / name).write_bytes(data)
        report["files"].append({"name": name, "size": len(data),
                                "sha256": _sha256(data)})
        log(f"  + {name}  {len(data)} bytes")

    if want_boot:
        for name in BOOTLOADERS:
            url = base.format(version=version, name=name)
            try:
                _save(name, _download(url, timeout))
            except Exception as exc:  # noqa: BLE001
                report["errors"].append(f"{name}: {exc}")
                log(f"  ! {name} 下载失败：{exc}")

    if want_menus:
        url = base.format(version=version, name=MENUS_ARCHIVE)
        try:
            data = _download(url, timeout)
            if verify and MENUS_ARCHIVE in checksums:
                got = _sha256(data)
                if got != checksums[MENUS_ARCHIVE]:
                    raise ValueError(f"{MENUS_ARCHIVE} SHA256 不匹配")
            (dest / MENUS_ARCHIVE).write_bytes(data)
            report["files"].append({"name": MENUS_ARCHIVE, "size": len(data),
                                    "sha256": _sha256(data)})
            log(f"  + {MENUS_ARCHIVE}  {len(data)} bytes")
            report["menus"] = _extract_menus(data, dest)
            log(f"  解出菜单 {len(report['menus'])} 个 → {dest / 'menus'}")
        except Exception as exc:  # noqa: BLE001
            report["errors"].append(f"{MENUS_ARCHIVE}: {exc}")
            log(f"  ! {MENUS_ARCHIVE} 下载/解包失败：{exc}")

    (dest / "manifest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["ok"] = not report["errors"]
    return report


def status(dest: Optional[Path] = None) -> dict[str, Any]:
    """本地产物就绪状态（不联网）。"""
    dest = Path(dest or default_dest())
    items = []
    for name, desc in BOOTLOADERS.items():
        path = dest / name
        items.append({"name": name, "desc": desc, "ready": path.is_file()
                      and path.stat().st_size > 0,
                      "size": path.stat().st_size if path.is_file() else 0})
    menus_dir = dest / "menus"
    menu_files = sorted(p.name for p in menus_dir.glob("*.ipxe")) \
        if menus_dir.is_dir() else []
    items.append({"name": "menus/", "desc": f"上游菜单集（{len(menu_files)} 个 .ipxe）",
                  "ready": bool(menu_files), "size": 0})
    return {"dest": str(dest), "items": items,
            "menu_entry": (f"http://<控制台>:8787/pxe/netbootxyz/menu.ipxe"
                           if menu_files else ""),
            "ready": all(i["ready"] for i in items)}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="获取 netboot.xyz 引导固件与上游菜单集")
    parser.add_argument("--version", default=DEFAULT_VERSION,
                        help=f"netboot.xyz 版本（默认 {DEFAULT_VERSION}）")
    parser.add_argument("--dest", default="", help="落地目录（默认 data/pxe/netbootxyz）")
    parser.add_argument("--only", default="all",
                        choices=("all", "boot", "menus"), help="只取哪一部分")
    parser.add_argument("--base", default="", help="下载基地址模板（含 {version} 与 {name}）")
    parser.add_argument("--no-verify", action="store_true", help="跳过 SHA256 校验")
    parser.add_argument("--timeout", type=float, default=300.0, help="单文件超时（秒）")
    parser.add_argument("--list", action="store_true", help="只列本地就绪状态，不下载")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args(argv)

    if args.list:
        info = status(Path(args.dest) if args.dest else None)
        if args.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"目录：{info['dest']}")
            for item in info["items"]:
                mark = "OK " if item["ready"] else "-- "
                print(f"  [{mark}] {item['name']:<28} {item['desc']}")
            if info["menu_entry"]:
                print(f"菜单入口（服务端分发后）：{info['menu_entry']}")
        return 0

    report = fetch(version=args.version,
                   dest=Path(args.dest) if args.dest else None,
                   only=args.only, base=args.base, verify=not args.no_verify,
                   timeout=args.timeout,
                   log=(lambda _m: None) if args.json else print)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("完成" if report["ok"] else "完成（有错误，见上）")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
