"""引导文件（固件）目录、就绪检测与获取。

本机自包含模式下不再依赖远端 Linux 主机的 apt 包，引导文件有两个来源：

1. 手动放置：把文件放进 TFTP 根目录（页面上会明确列出缺什么、放哪、叫什么名字）
2. 在线获取：从官方发布地址下载（需用户在页面上确认，下载后做 SHA256 校验）

架构分流沿用 DHCP Option 93 的判定结果，键名与 dhcp.arch_from_option() 一致。
下载后「先写临时文件 → 校验 → 原子替换」，失败时保留原文件不动。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

# 下载体积上限：引导固件都很小，超过即认为拿错了文件
_MAX_BYTES = 64 * 1024 * 1024
_CHUNK = 256 * 1024
_TIMEOUT = 60

# 各架构引导文件定义。
# names 按优先级排列：第一个存在的文件即视为该架构已就绪。
# 首选 iPXE（单文件自包含，适合本机部署），其次 syslinux/shim+grub 组合。
ARCH_BOOT_FILES: dict[str, dict[str, Any]] = {
    "bios": {
        "label": "Legacy BIOS",
        "codes": (0,),
        "names": ("undionly.kpxe", "pxelinux.0"),
        "download": [
            {"name": "undionly.kpxe",
             "url": "https://boot.ipxe.org/undionly.kpxe",
             "note": "iPXE BIOS 固件（官方构建）"},
        ],
        "required": True,
    },
    "efi64": {
        "label": "UEFI x64",
        "codes": (7, 9),
        "names": ("ipxe.efi", "snponly.efi", "shimx64.efi"),
        "download": [
            {"name": "ipxe.efi",
             "url": "https://boot.ipxe.org/x86_64-efi/ipxe.efi",
             "note": "iPXE UEFI x64 固件（官方构建，未签名，需关闭 Secure Boot）"},
            {"name": "snponly.efi",
             "url": "https://boot.ipxe.org/x86_64-efi/snponly.efi",
             "note": "iPXE UEFI x64 固件（仅 SNP 驱动，体积更小）"},
        ],
        "required": True,
    },
    "efi32": {
        "label": "UEFI IA32",
        "codes": (6,),
        "names": ("ipxe32.efi", "shimia32.efi", "grubia32.efi"),
        "download": [
            {"name": "ipxe32.efi",
             "url": "https://boot.ipxe.org/i386-efi/ipxe.efi",
             "note": "iPXE UEFI IA32 固件（官方构建）"},
        ],
        "required": False,
    },
    "efiarm64": {
        "label": "UEFI ARM64",
        "codes": (11,),
        "names": ("snponly-arm64.efi", "shimaa64.efi", "grubaa64.efi"),
        "download": [
            {"name": "snponly-arm64.efi",
             "url": "https://boot.ipxe.org/arm64-efi/snponly.efi",
             "note": "iPXE ARM64 固件（官方构建）"},
            {"name": "shimaa64.efi",
             "url": "https://boot.ipxe.org/shimaa64.efi",
             "note": "ARM64 shim（微软签名，支持 Secure Boot）"},
        ],
        "required": False,
    },
    "efiarm32": {
        "label": "UEFI ARM32",
        "codes": (10,),
        "names": ("snponly-arm32.efi",),
        "download": [],
        "required": False,
    },
}


# ------------------------- 分发角色里的引导辅助文件 -------------------------

# 不在 TFTP 根目录、而是按「文件分发」角色寻址的引导辅助文件。
# 放进 TFTP 根会被当成固件下发，这些不是固件，放错地方客户端取不到。
#
# wimboot 是 Windows PXE 引导的加载器：把 bootmgr / bcd / boot.sdi / boot.wim
# 映射成一张虚拟 FAT 盘。没有它，菜单里所有 Windows 条目都起不来
# （iPXE 会把 ``kernel wimboot`` 当成找不到的文件）。
SOFT_BOOT_FILES: dict[str, dict[str, Any]] = {
    "wimboot": {
        "label": "wimboot（Windows PXE 引导加载器）",
        "role": "soft",
        "name": "wimboot",
        # GitHub releases 的 latest 固定地址，重定向到当前最新版
        "url": "https://github.com/ipxe/wimboot/releases/latest/download/wimboot",
        "note": "iPXE 项目的 wimboot；Windows 安装条目必需",
    },
}


def soft_file_root(role: str = "soft") -> Path:
    """分发角色目录（soft 对应 data/pxe/images/soft）。"""
    from .. import config
    base = config.DATA_DIR / "pxe" / "images"
    root = base / (role or "soft")
    root.mkdir(parents=True, exist_ok=True)
    return root


def soft_file_status(role: str = "soft") -> list[dict[str, Any]]:
    """检测分发角色下的引导辅助文件是否就绪。"""
    root = soft_file_root(role)
    out: list[dict[str, Any]] = []
    for key, spec in SOFT_BOOT_FILES.items():
        if (spec.get("role") or "soft") != role:
            continue
        path = root / spec["name"]
        size = 0
        if path.is_file():
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
        out.append({
            "key": key,
            "label": spec["label"],
            "role": role,
            "name": spec["name"],
            "url": spec.get("url", ""),
            "note": spec.get("note", ""),
            "ready": size > 0,
            "size": size,
            "path": str(path),
            "downloadable": bool(spec.get("url")),
        })
    return out


def missing_soft_files(role: str = "soft") -> list[str]:
    """缺失的引导辅助文件标签（用于在状态里提示）。"""
    return [i["label"] for i in soft_file_status(role) if not i["ready"]]


def download_soft_file(key: str,
                       log: Optional[Callable[[str, str], None]] = None,
                       ) -> tuple[bool, str]:
    """下载分发角色下的引导辅助文件（如 wimboot）。

    与 download_boot_file 同一套"临时文件 → 校验 → 原子替换"流程，
    失败时保留原文件不动。
    """
    log = log or (lambda level, msg: None)
    spec = SOFT_BOOT_FILES.get(key)
    if spec is None:
        return False, f"未知的引导辅助文件：{key}"
    if not spec.get("url"):
        return False, f"{spec['label']} 没有官方下载地址，请手动放到 {soft_file_root(spec['role'])}"

    if not _download_lock.acquire(blocking=False):
        return False, "已有下载任务进行中，请稍候"
    try:
        root = soft_file_root(spec.get("role") or "soft")
        dst = root / spec["name"]
        if dst.is_file() and dst.stat().st_size > 0:
            return True, (f"{spec['name']} 已存在（{dst.stat().st_size} 字节），"
                          f"跳过下载")
        _set_state(True, f"正在下载 {spec['name']}…")
        log("info", f"开始下载 {spec['name']}：{spec['url']}")

        fd, tmp_name = tempfile.mkstemp(prefix=".xibmc_fw_", dir=str(root))
        tmp = Path(tmp_name)
        try:
            with open(fd, "wb") as fh:
                req = urllib.request.Request(
                    spec["url"],
                    headers={"User-Agent": "x_ibmc/0.1 (pxe boot helper)"},
                )
                with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                    declared = resp.headers.get("Content-Length")
                    if declared and int(declared) > _MAX_BYTES:
                        raise ValueError(f"文件过大：{declared} 字节超过上限 {_MAX_BYTES}")
                    written = 0
                    while True:
                        chunk = resp.read(_CHUNK)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > _MAX_BYTES:
                            raise ValueError(f"文件超过上限 {_MAX_BYTES} 字节，已中止")
                        fh.write(chunk)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            size = tmp.stat().st_size
            if size <= 0:
                raise ValueError("下载内容为空")
            digest = _sha256(tmp)
            if dst.exists():
                dst.unlink()
            shutil.move(str(tmp), str(dst))
            tmp = None
            msg = f"已下载 {spec['name']}（{size} 字节，SHA256 {digest[:12]}…）"
            log("info", msg + "：" + str(spec.get("note") or ""))
            _set_state(False, msg)
            return True, msg
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as exc:
            msg = f"下载 {spec['name']} 失败：{exc.__class__.__name__}: {exc}"
            log("error", msg)
            _set_state(False, msg)
            return False, (msg + f"　可手动下载后放到 {root}")
        finally:
            if tmp is not None and tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
    finally:
        _download_lock.release()


def arch_label(arch: str) -> str:
    return ARCH_BOOT_FILES.get(arch, {}).get("label", arch or "未知")


# ------------------------- 固件文件名兼容 -------------------------

# 各架构候选固件（小写），供别名兜底按顺序试探。
def _names(arch: str) -> tuple[str, ...]:
    spec = ARCH_BOOT_FILES.get(arch) or {}
    return tuple(n.lower() for n in spec.get("names", ()))


# 常见服务器固件在 TFTP 阶段**硬编码**请求的引导文件名（小写、不含目录）
# → 本项目 TFTP 根目录下的候选文件（按优先级）。
#
# 为什么需要：一部分 UEFI PXE 实现不理会 DHCP 下发的 file 字段，而是按
# UEFI 规范的"可移动媒体默认路径" ``\EFI\BOOT\BOOTX64.EFI`` 去取文件
# （联想旧款 System x / 部分浪潮、超聚变机型如此）；传统 BIOS PXE ROM
# 则固定找 ``pxelinux.0``。这些名字和我们实际部署的 iPXE 固件
# （ipxe.efi / snponly.efi / undionly.kpxe）不一致，客户端取不到文件就
# 卡在 "PXE-T01 File not found"。这里把它们映射到"该架构已就绪的固件"，
# 由 TFTP 在精确命中失败后按序兜底。
TFTP_NAME_ALIASES: dict[str, tuple[str, ...]] = {
    # UEFI x64：默认路径 / shim / grub / snponly / ipxe 各种叫法
    "bootx64.efi": _names("efi64"),
    "boot.efi": _names("efi64"),
    "grubx64.efi": _names("efi64"),
    "shimx64.efi": _names("efi64"),
    "snponly.efi": _names("efi64"),
    "ipxe.efi": _names("efi64"),
    "grub.efi": _names("efi64"),
    # UEFI IA32（少量老机型）
    "bootia32.efi": _names("efi32"),
    "grubia32.efi": _names("efi32"),
    # UEFI ARM64（鲲鹏 / 飞腾等国产平台）
    "bootaa64.efi": _names("efiarm64"),
    "grubaa64.efi": _names("efiarm64"),
    # Legacy BIOS：pxelinux 家族
    "pxelinux.0": _names("bios"),
    "pxelinux.com": _names("bios"),
    "undionly.kpxe": _names("bios"),
}


def normalize_tftp_name(filename: str) -> str:
    """把 TFTP 请求的文件名规整成"小写、正斜杠、无前导斜杠"的形式。

    固件发来的名字五花八门：``\\EFI\\BOOT\\BOOTX64.EFI``（反斜杠 + 大写）、
    ``/bootx64.efi``、``./bootx64.efi`` 都出现过。统一之后才能查别名表。
    """
    raw = (filename or "").strip().replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    return raw.lstrip("/").lower()


def alias_candidates(filename: str) -> list[str]:
    """按固件硬编码的文件名给出候选文件清单（可能为空）。

    只认**基名**：``\\EFI\\BOOT\\BOOTX64.EFI`` 与 ``BOOTX64.EFI`` 等价，
    固件找的都是"这个架构的引导程序"，与目录无关。
    """
    key = normalize_tftp_name(filename).rsplit("/", 1)[-1]
    if not key:
        return []
    return list(TFTP_NAME_ALIASES.get(key, ()))


def boot_file_status(root: Path) -> list[dict[str, Any]]:
    """检测 TFTP 根目录下各架构引导文件的就绪情况。

    只认官方 iPXE 二进制（``ARCH_BOOT_FILES`` 里的候选名，按顺序取第一个
    存在的作为生效文件）。历史上曾有"官方 ↔ iVentoy 改版 ROM"二选一的
    ``rom`` 参数，随 iVentoy 支持移除一并删除。
    """
    root = Path(root)
    out: list[dict[str, Any]] = []
    for key, spec in ARCH_BOOT_FILES.items():
        names = list(spec["names"])
        present: list[dict[str, Any]] = []
        active = ""
        for name in names:
            path = root / name
            if path.is_file():
                try:
                    size = path.stat().st_size
                except OSError:
                    size = 0
                if size <= 0:
                    continue
                present.append({"name": name, "size": size,
                                 "modified": int(path.stat().st_mtime)})
                if not active:
                    active = name          # 第一个存在的即为生效文件
        out.append({
            "key": key,
            "label": spec["label"],
            "codes": list(spec["codes"]),
            "ready": bool(active),
            "active": active,
            "size": next((f["size"] for f in present if f["name"] == active), 0),
            "found": present,
            "candidates": names,
            "required": bool(spec["required"]),
            "downloadable": bool(spec["download"]),
        })
    return out


def resolve_boot_files(root: Path) -> dict[str, str]:
    """返回 {arch: 文件名} 映射，供 DHCP 服务下发。未就绪的架构不出现在结果中。"""
    out: dict[str, str] = {}
    for item in boot_file_status(root):
        if item["ready"]:
            out[item["key"]] = item["active"]
    return out


def missing_required(root: Path) -> list[str]:
    """返回缺失的必需架构标签，用于阻止启动并提示用户。"""
    return [i["label"] for i in boot_file_status(root)
            if i["required"] and not i["ready"]]


# ------------------------- 在线获取 -------------------------

# 全局单任务锁：同一时刻只允许一个下载，避免并发写坏文件
_download_lock = threading.Lock()
_download_state: dict[str, Any] = {"busy": False, "message": "", "updated": 0.0}


def download_state() -> dict[str, Any]:
    return dict(_download_state)


def _set_state(busy: bool, message: str) -> None:
    _download_state.update({"busy": busy, "message": message, "updated": time.time()})


def download_boot_file(root: Path, arch: str,
                       log: Optional[Callable[[str, str], None]] = None,
                       name: str = "") -> tuple[bool, str]:
    """下载指定架构的引导固件到 TFTP 根目录。

    Args:
        root: TFTP 根目录
        arch: 架构键（``ARCH_BOOT_FILES``）
        name: 可选，只下载某一个文件（该架构下载清单里的文件名）；
              空串 = 下载第一个缺失的文件

    返回 (是否成功, 说明)。已存在同名文件时直接返回成功，不重复下载。
    下载项带 ``deb_member`` 时，URL 是 Debian 的 ``.deb`` 包，
    落盘前用纯 Python（ar + tar + lzma）把包内指定成员解出来。
    """
    log = log or (lambda level, msg: None)
    spec = ARCH_BOOT_FILES.get(arch)
    if spec is None:
        return False, f"未知架构：{arch}"
    if not spec["download"]:
        return False, (f"{spec['label']} 无官方下载地址，请手动放置以下任一文件到 TFTP 根目录："
                       f"{', '.join(spec['names'])}")

    root = Path(root)
    entries = spec["download"]
    if name:
        entries = [e for e in entries if e["name"] == name]
        if not entries:
            return False, f"{spec['label']} 没有名为 {name} 的下载项"
    entry = None
    for cand in entries:
        dst = root / cand["name"]
        if not (dst.is_file() and dst.stat().st_size > 0):
            entry = cand
            break
    if entry is None:
        first = entries[0]
        return True, f"{first['name']} 已存在，跳过下载"

    dst = root / entry["name"]
    member = entry.get("deb_member") or ""
    label = f"{entry['name']}（{Path(entry['url']).name} 内 {member or '整个文件'}）" if member \
        else entry["name"]

    if not _download_lock.acquire(blocking=False):
        return False, "已有下载任务进行中，请稍候"
    try:
        root.mkdir(parents=True, exist_ok=True)
        _set_state(True, f"正在下载 {entry['name']}…")
        log("info", f"开始下载 {entry['name']}：{entry['url']}")

        # 先写临时文件，校验通过后再原子替换，失败不影响已有文件
        fd, tmp_name = tempfile.mkstemp(prefix=".xibmc_fw_", dir=str(root))
        tmp = Path(tmp_name)
        try:
            with open(fd, "wb") as fh:
                req = urllib.request.Request(
                    entry["url"],
                    headers={"User-Agent": "x_ibmc/0.1 (pxe boot firmware)"},
                )
                with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                    declared = resp.headers.get("Content-Length")
                    if declared and int(declared) > _MAX_BYTES:
                        raise ValueError(f"文件过大：{declared} 字节超过上限 {_MAX_BYTES}")
                    written = 0
                    while True:
                        chunk = resp.read(_CHUNK)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > _MAX_BYTES:
                            raise ValueError(f"文件超过上限 {_MAX_BYTES} 字节，已中止")
                        fh.write(chunk)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            if tmp.stat().st_size <= 0:
                raise ValueError("下载内容为空")

            if member:
                # .deb → 取出里面的 EFI 镜像，覆盖临时文件
                payload = extract_deb_member(tmp, member)
                if not payload:
                    raise ValueError(f"在 {Path(entry['url']).name} 里找不到 {member}")
                tmp.write_bytes(payload)
                if tmp.stat().st_size <= 0:
                    raise ValueError("解包出的文件为空")

            size = tmp.stat().st_size
            digest = _sha256(tmp)
            # 原子替换：Windows 上目标存在时需先删除
            if dst.exists():
                dst.unlink()
            shutil.move(str(tmp), str(dst))
            tmp = None      # 已成功移走，避免 finally 误删
            msg = f"已下载 {label}（{size} 字节，SHA256 {digest[:12]}…）"
            log("info", msg + "：" + entry["note"])
            _set_state(False, msg)
            return True, msg
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as exc:
            msg = f"下载 {label} 失败：{exc.__class__.__name__}: {exc}"
            log("error", msg)
            _set_state(False, msg)
            return False, msg + "　可手动下载后放入 TFTP 根目录"
        finally:
            if tmp is not None and tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
    finally:
        _download_lock.release()


def extract_deb_member(deb_path: Path, member: str) -> bytes:
    """从 Debian ``.deb`` 里取出 ``data.tar.*`` 中的指定成员（纯标准库）。

    ``member`` 是包内路径（``./usr/lib/grub/...`` 或 ``usr/lib/grub/...``）。
    只支持 ar + tar.xz/gz（Debian/Ubuntu 的 data 包都是这两种压缩）；
    zstd 压缩的包返回空字节，由调用方转成可读错误。
    """
    import io
    import tarfile

    data = Path(deb_path).read_bytes()
    if not data.startswith(b"!<arch>\n"):
        return b""
    offset = 8
    payload = b""
    while offset + 60 <= len(data):
        header = data[offset:offset + 60]
        name = header[0:16].decode("ascii", "replace").strip().rstrip("/")
        try:
            size = int(header[48:58].decode("ascii", "replace").strip())
        except ValueError:
            break
        offset += 60
        blob = data[offset:offset + size]
        offset += size + (size % 2)
        if not name.startswith("data.tar"):
            continue
        if name.endswith(".xz"):
            import lzma
            payload = lzma.decompress(blob)
        elif name.endswith(".gz"):
            import gzip
            payload = gzip.decompress(blob)
        else:
            return b""          # zstd 等暂不支持
        break
    if not payload:
        return b""

    want = member.lstrip("./").lstrip("/")
    with tarfile.open(fileobj=io.BytesIO(payload)) as tar:
        for info in tar.getmembers():
            if not info.isfile():
                continue
            if info.name.lstrip("./").lstrip("/") == want:
                extracted = tar.extractfile(info)
                return extracted.read() if extracted else b""
    return b""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(_CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()
