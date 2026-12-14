"""PXE 镜像目录的「OS 家族 + 版本」寻址体系。

背景：解压目录原来只有一层 ``IMAGES_ROOT/<os_type>``（``ubuntu`` / ``centos`` …），
同家族不同版本的 ISO 解压后会**互相覆盖**，现场想同时保留 22.04 与 24.04
是不可能的。本模块把版本收进目录名：

    data/pxe/images/ubuntu-24.04/vmlinuz      # 新布局（带版本）
    data/pxe/images/ubuntu/vmlinuz            # 旧布局（无版本，仍被识别）

``image_key`` 就是菜单里引用的那一层目录名（``os_key``），因此
``menu.default_menu`` / ``menu_template`` / HTTP 分发三处共用同一套寻址规则。

设计取舍：用一层扁平目录而不是 ``<os_type>/<version>`` 两层，因为 iPXE 菜单里
的路径是 ``${base}/pxe/images/<key>/vmlinuz``，扁平 key 可以直接嵌入，
不需要在渲染时再拼两层；同时也兼容历史数据与手工整理的目录。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from .. import config

# 镜像根目录。这里直接按 config 推导而不是 `from .service import IMAGES_ROOT`：
# service 本身要 import 本模块（渲染菜单时列镜像），反向导入会构成循环。
IMAGES_ROOT = config.DATA_DIR / "pxe" / "images"

# 与 iso_catalog.detect_os_type 的返回值保持一致；额外的 pe/soft 是
# 工具盘与工具包目录，也按同样规则寻址。
KNOWN_OS_TYPES: tuple[str, ...] = (
    "ubuntu-desktop", "centos-desktop", "rocky-desktop", "alma-desktop",
    "debian-desktop", "fedora-desktop", "windows-server", "windows-desktop",
    "ubuntu", "centos", "rocky", "alma", "openeuler", "kylin",
    "debian", "fedora", "opensuse", "sles", "esxi", "windows", "generic",
    "pe", "soft",
)

# 版本号：24.04 / 7 / 2012r2 / 10 / 7.0U3m（取数字与点号部分）
_VERSION_RE = re.compile(r"(?<!\d)(\d+(?:\.\d+){0,2})(?!\d)")
# 目录名里允许的字符（其余在 sanitize_version 中被替换）
_UNSAFE_RE = re.compile(r"[^0-9A-Za-z._-]+")

KERNEL_NAME = "vmlinuz"
INITRD_NAME = "initrd.img"
WIM_NAME = "boot.wim"


def sanitize_version(text: Any) -> str:
    """把用户输入 / ISO 文件名里的版本号归一成目录名安全的形式。

    ``"v24.04 LTS"`` → ``"24.04"``；``""`` → ``""``（表示无版本）。
    只保留数字、点、字母、``-`` 与 ``_``，避免目录穿越或非法文件名。
    """
    raw = str(text or "").strip()
    if not raw:
        return ""
    match = _VERSION_RE.search(raw)
    if match:
        return match.group(1).strip(".")
    cleaned = _UNSAFE_RE.sub("-", raw).strip("-._")
    return cleaned[:32]


def version_of(iso_name: str) -> str:
    """从 ISO 文件名提取版本号（``ubuntu-24.04-live-server-amd64.iso`` → ``24.04``）。

    与 ``iso_catalog._parse_version`` 的差别：这里对 ``V10`` / ``2012_r2``
    这类写法也取数字部分，因为目录名要的是"能区分版本"的短串。
    **只认数字版本号**，文件名里没有版本信息时返回空串（调用方据此退回
    不带版本的旧目录布局），不会把整个文件名塞进目录名。
    """
    match = _VERSION_RE.search(str(iso_name or ""))
    if not match:
        return ""
    return match.group(1).strip(".")


def image_key(os_type: str, version: str = "") -> str:
    """``(ubuntu, 24.04)`` → ``ubuntu-24.04``；version 为空时退回 ``ubuntu``。"""
    base = (os_type or "").strip()
    ver = sanitize_version(version)
    return f"{base}-{ver}" if ver else base


def parse_image_key(key: str) -> tuple[str, str]:
    """``ubuntu-24.04`` → ``("ubuntu", "24.04")``；``ubuntu`` → ``("ubuntu", "")``。

    按**已知 os_type 最长前缀**切分，否则 ``ubuntu-desktop-24.04`` 会被误判成
    ``("ubuntu", "desktop-24.04")``。未知前缀整串当 os_type（手工目录也可用）。
    """
    raw = (key or "").strip().strip("/")
    if not raw:
        return "", ""
    for known in KNOWN_OS_TYPES:            # 元组已按长度降序意图排列
        if raw == known:
            return known, ""
        if raw.startswith(known + "-"):
            return known, raw[len(known) + 1:]
    # 未知家族：按最后一个 "-" 切，尾巴像版本号时才认为是版本，
    # 这样手工建的 mytool-1.0 / winpe-2024 也能被正确识别
    head, sep, tail = raw.rpartition("-")
    if sep and head and _VERSION_RE.fullmatch(tail or ""):
        return head, tail
    return raw, ""


def os_type_of(key: str) -> str:
    return parse_image_key(key)[0]


def version_of_key(key: str) -> str:
    return parse_image_key(key)[1]


def has_boot_files(directory: Path) -> bool:
    """目录里是否存在可引导文件（公开给菜单渲染用）。

    要认三种布局，漏一种菜单就会少一批条目：

    - Linux：``vmlinuz`` + ``initrd.img``；
    - Windows 旧版（扁平）：``boot.wim`` 在目录根部；
    - Windows 新版 / ESXi：引导文件在 ``x64/`` 子目录下
      （``x64/sources/boot.wim`` / ``x64/bootmgr``），ESXi 则是
      ``boot.cfg`` + ``b.b00``——它们都没有 vmlinuz，也不是扁平的 boot.wim。
    """
    if not directory.is_dir():
        return False
    kernel = directory / KERNEL_NAME
    initrd = directory / INITRD_NAME
    if (kernel.is_file() and kernel.stat().st_size > 0
            and initrd.is_file() and initrd.stat().st_size > 0):
        return True
    flat_wim = directory / WIM_NAME
    if flat_wim.is_file() and flat_wim.stat().st_size > 0:
        return True
    # Windows 新版：x64/sources/boot.wim 或 x64/bootmgr
    for rel in ("x64/sources/boot.wim", "x64/bootmgr", "x64/bootmgr.efi"):
        path = directory / rel
        if path.is_file() and path.stat().st_size > 0:
            return True
    # ESXi：boot.cfg + b.b00（内核是 multiboot 镜像，不是 vmlinuz）
    for rel in ("boot.cfg", "b.b00"):
        path = directory / rel
        if path.is_file() and path.stat().st_size > 0:
            return True
    return False


def _dir_size(directory: Path) -> int:
    total = 0
    try:
        for child in directory.rglob("*"):
            try:
                if child.is_file():
                    total += child.stat().st_size
            except OSError:
                continue
    except OSError:
        return 0
    return total


def _describe(key: str, directory: Path) -> dict[str, Any]:
    os_type, version = parse_image_key(key)
    kernel = directory / KERNEL_NAME
    initrd = directory / INITRD_NAME
    wim = directory / WIM_NAME
    entry: dict[str, Any] = {
        "key": key,
        "image_key": key,
        "os_type": os_type,
        "version": version,
        "dir": str(directory),
        "relative_dir": directory.name,
        "legacy": not version,
        "size_bytes": _dir_size(directory),
        "has_kernel": kernel.is_file() and kernel.stat().st_size > 0,
        "has_initrd": initrd.is_file() and initrd.stat().st_size > 0,
        "has_wim": wim.is_file() and wim.stat().st_size > 0,
    }
    entry["boot_ready"] = bool(entry["has_kernel"] and entry["has_initrd"]) or bool(entry["has_wim"])
    entry["label"] = f"{os_type} {version}".strip()
    return entry


def list_images() -> list[dict[str, Any]]:
    """扫描镜像根目录，返回所有可引导的镜像版本（新旧布局都认）。

    两种布局：
    * ``IMAGES_ROOT/<key>`` 直接含引导文件 → key 就是目录名；
    * ``IMAGES_ROOT/<os_type>/<version>`` 两层 → key 拼成 ``<os_type>-<version>``，
      方便手工按家族归档，也兼容以后想改成两层目录的部署。
    """
    out: list[dict[str, Any]] = []
    if not IMAGES_ROOT.is_dir():
        return out
    for top in sorted(IMAGES_ROOT.iterdir()):
        if not top.is_dir():
            continue
        if has_boot_files(top):
            out.append(_describe(top.name, top))
            continue
        # 容器目录：子目录各自是一个版本
        nested = False
        for child in sorted(top.iterdir()):
            if child.is_dir() and has_boot_files(child):
                out.append(_describe(f"{top.name}-{child.name}", child))
                nested = True
        if not nested and not any(top.iterdir()):
            # 空目录也给一条记录，便于前端显示"已创建但未解压"
            out.append(_describe(top.name, top))
    return out


def image_map() -> dict[str, dict[str, Any]]:
    """``key -> 记录``，供菜单渲染与模板校验 O(1) 查找。"""
    return {rec["key"]: rec for rec in list_images()}


def resolve_dir(key: str) -> Optional[Path]:
    """key → 目录；不存在返回 None。"""
    if not key:
        return None
    candidate = IMAGES_ROOT / key
    if candidate.is_dir():
        return candidate
    # 兼容两层布局：ubuntu-24.04 → ubuntu/24.04
    os_type, version = parse_image_key(key)
    if version:
        nested = IMAGES_ROOT / os_type / version
        if nested.is_dir():
            return nested
    return None


def exists(key: str) -> bool:
    return resolve_dir(key) is not None


def versions_by_os_type() -> dict[str, list[dict[str, Any]]]:
    """按 os_type 分组的镜像清单（前端版本下拉的数据源）。"""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for rec in list_images():
        grouped.setdefault(rec["os_type"], []).append(rec)
    for records in grouped.values():
        records.sort(key=lambda r: (not r["legacy"], r["version"]))
    return grouped


def latest_key(os_type: str) -> str:
    """该家族当前"最新"的镜像 key：优先带版本号的目录，按版本号排序。"""
    records = versions_by_os_type().get(os_type) or []
    versioned = [r for r in records if r["version"]]
    pool = versioned or records
    if not pool:
        return os_type
    return sorted(pool, key=lambda r: _version_tuple(r["version"]))[-1]["key"]


def _version_tuple(version: str) -> tuple[int, ...]:
    parts = []
    for chunk in str(version or "").split("."):
        digits = re.match(r"\d+", chunk)
        parts.append(int(digits.group(0)) if digits else 0)
    return tuple(parts) or (0,)
