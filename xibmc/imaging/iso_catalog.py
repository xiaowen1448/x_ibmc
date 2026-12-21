"""PXE ISO 目录管理：注册、导入、boot_strategy 决策。

设计目标（对应架构方案 Phase 1）：

* ISO 从平铺文件变为受管目录条目，带 OS 家族/版本/架构元数据；
* 导入时自动探测 OS 类型并决定**引导策略**，优先避免完整 ISO 下载：
    - ubuntu        → full-iso（url= 官方完整 live ISO，casper 对官方结构必识别）
    - centos/rocky/alma/fedora/opensuse → http-dir（inst.repo 指向 HTTP 托管的 ISO）
    - debian        → http-dir  （preseed + HTTP 目录）
    - windows*      → wimboot   （boot.wim 走 HTTP）
    - 其他/未知      → full-iso  （url=*.iso 回退，仅在前述策略不可用时使用）
* 提取产物落在 IMAGES_ROOT/<os>，供菜单渲染与 HTTP 服务使用。

所有路径均限制在 ISO 目录 / IMAGES_ROOT 内，防止目录穿越。
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from .. import storage
from . import eiso, image_versions

log = logging.getLogger("xibmc.imaging.iso_catalog")

# boot_strategy 常量
STRATEGY_CIFS = "cifs"
STRATEGY_HTTP_DIR = "http-dir"
STRATEGY_WIMBOOT = "wimboot"
STRATEGY_ESXI = "esxi"
STRATEGY_FULL_ISO = "full-iso"

# OS 家族 → 引导策略
_STRATEGY_BY_FAMILY: dict[str, str] = {
    # Ubuntu 走 url=<官方完整 live ISO>：casper 对官方包的结构 100% 认。
    # 曾经是 cifs（后来试过自建 casper 小 ISO），现场实测
    # "Unable to find a live file system on the network"，都不通，见 menu._guess_iso。
    "ubuntu": STRATEGY_FULL_ISO,
    "ubuntu-desktop": STRATEGY_FULL_ISO,
    "centos": STRATEGY_HTTP_DIR,
    "centos-desktop": STRATEGY_HTTP_DIR,
    "rocky": STRATEGY_HTTP_DIR,
    "rocky-desktop": STRATEGY_HTTP_DIR,
    "alma": STRATEGY_HTTP_DIR,
    "alma-desktop": STRATEGY_HTTP_DIR,
    "fedora": STRATEGY_HTTP_DIR,
    "opensuse": STRATEGY_HTTP_DIR,
    "debian": STRATEGY_HTTP_DIR,
    "debian-desktop": STRATEGY_HTTP_DIR,
    "windows": STRATEGY_WIMBOOT,
    "windows-server": STRATEGY_WIMBOOT,
    "windows-desktop": STRATEGY_WIMBOOT,
    # RHEL 生态衍生版与国产发行版同样走 inst.stage2 HTTP 目录
    "openeuler": STRATEGY_HTTP_DIR,
    "kylin": STRATEGY_HTTP_DIR,
    # ESXi 没有 vmlinuz：内核是 b.b00 + boot.cfg 列出的一堆驱动模块，
    # 走 chain bootx64.efi / mboot.c32，与 Linux 那套完全不同
    "esxi": STRATEGY_ESXI,
}

# 家族归一化：把带 -desktop/-server 后缀的变体归到主家族，用于策略查询
_FAMILY_ALIASES: dict[str, str] = {
    "ubuntu-desktop": "ubuntu",
    "ubuntu-server": "ubuntu",
    "centos-desktop": "centos",
    "rocky-desktop": "rocky",
    "alma-desktop": "alma",
    "debian-desktop": "debian",
    "windows-server": "windows",
    "windows-desktop": "windows",
}

_VENDOR_DISPLAY = {
    "ubuntu": "Ubuntu",
    "centos": "CentOS",
    "rocky": "Rocky Linux",
    "alma": "AlmaLinux",
    "fedora": "Fedora",
    "opensuse": "openSUSE",
    "debian": "Debian",
    "windows": "Windows",
    "openeuler": "openEuler",
    "kylin": "Kylin",
    "esxi": "VMware ESXi",
}


def detect_os_type(iso_name: str) -> str:
    """ISO 文件名 → OS 家族。

    只看文件名：现场 ISO 命名基本规范（``ubuntu-24.04-live-server``），
    要更准的判定得打开 ISO 读 volume id，那是 eiso.probe_iso 的活。
    """
    low = (iso_name or "").lower()
    if "ubuntu" in low:
        return "ubuntu-desktop" if "desktop" in low else "ubuntu"
    if "centos" in low or "rhel" in low or "redhat" in low:
        return "centos"
    if "rocky" in low:
        return "rocky"
    if "alma" in low:
        return "alma"
    if "openeuler" in low:
        return "openeuler"
    if "kylin" in low:
        return "kylin"
    if "debian" in low:
        return "debian"
    if "fedora" in low:
        return "fedora"
    if "opensuse" in low or "suse" in low:
        return "opensuse"
    if "esxi" in low or "vmware" in low:
        return "esxi"
    if "windows" in low or "win" in low:
        return "windows-server" if "server" in low else "windows"
    return "generic"


@dataclass
class ISORecord:
    """目录中的一条 ISO 记录（storage 行的轻量视图）。"""

    id: int = 0
    filename: str = ""
    display_name: str = ""
    os_family: str = ""
    os_variant: str = ""
    version: str = ""
    arch: str = "amd64"
    size_bytes: int = 0
    sha256: str = ""
    source: str = "import"
    boot_strategy: str = ""
    status: str = "pending"
    error_msg: str = ""
    created_at: str = ""
    updated_at: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "ISORecord":
        known = {f for f in cls.__dataclass_fields__ if f != "extra"}
        return cls(**{k: row[k] for k in row if k in known}, extra=row)

    def to_dict(self) -> dict[str, Any]:
        return {**self.__dict__}

    @property
    def image_key(self) -> str:
        """该 ISO 的镜像版本 key（``ubuntu-24.04`` / ``centos-7``）。

        直启架构下没有"解压目录"这个概念：key 完全由家族 + 版本推导，
        菜单/模板渲染与无人值守脚本的版本化命名都用它。
        """
        from . import image_versions
        return image_versions.image_key(self.os_family or "generic",
                                        self.version or "")


def _sha256_of(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def _parse_version(name: str) -> str:
    """从文件名提取版本号，如 24.04 / 22.04.4 / 2019。"""
    kylin = re.search(r"\bV(\d+)(?:[\s_-]*(SP\d+))?\b", name, re.IGNORECASE)
    if kylin:
        return f"V{kylin.group(1)}{(' ' + kylin.group(2).upper()) if kylin.group(2) else ''}"
    windows = re.search(r"Windows\s+Server\s+(\d{4})", name, re.IGNORECASE)
    if windows:
        return windows.group(1)
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", name)
    return m.group(1) if m else ""


def _parse_arch(name: str) -> str:
    low = name.lower()
    if "arm64" in low or "aarch64" in low:
        return "aarch64"
    if "i386" in low or "i686" in low or "x86" in low and "x86_64" not in low and "amd64" not in low:
        return "i386"
    return "x86_64"


def _parse_variant(name: str) -> str:
    low = name.lower()
    if "desktop" in low:
        return "desktop"
    if "minimal" in low:
        return "minimal"
    if "live-server" in low or "server" in low:
        return "server"
    if "netinst" in low:
        return "netinst"
    return ""


def _build_display_name(os_family: str, variant: str, version: str, arch: str) -> str:
    vendor = _VENDOR_DISPLAY.get(_FAMILY_ALIASES.get(os_family, os_family), os_family.title())
    parts = [vendor]
    if variant:
        parts.append(variant.capitalize())
    if version:
        parts.append(version)
    if arch and arch != "x86_64":
        parts.append(arch)
    return " ".join(parts)


def analyze_iso_metadata(path: str | Path) -> dict[str, Any]:
    """读取 ISO 文件名和卷标，自动识别系统、版本与架构。"""
    path = Path(path)
    volume_label = ""
    try:
        import pycdlib

        iso = pycdlib.PyCdlib()
        try:
            iso.open(str(path))
            try:
                volume_label = bytes(iso.pvd.volume_identifier).decode("utf-8", "ignore").strip()
            except Exception:
                volume_label = ""
        finally:
            iso.close()
    except Exception:
        volume_label = ""
    text = f"{path.name} {volume_label}".strip()
    os_family = detect_os_type(text)
    variant = _parse_variant(text)
    version = _parse_version(text)
    arch = _parse_arch(text)
    return {
        "filename": path.name,
        "display_name": _build_display_name(os_family, variant, version, arch),
        "os_family": os_family,
        "os_variant": variant,
        "version": version,
        "arch": arch,
        "volume_label": volume_label,
        "size": path.stat().st_size if path.exists() else 0,
    }


def validate_iso_file(path: str | Path) -> dict[str, Any]:
    """校验 ISO 完整性与常见引导文件，不提取镜像内容。"""
    path = Path(path)
    result: dict[str, Any] = {
        "validation": "invalid", "bootable": False, "valid": False,
        "message": "", "sha256": "",
    }
    if not path.is_file():
        result.update({"validation": "missing", "message": f"源文件不存在：{path}"})
        return result
    try:
        result["sha256"] = _sha256_of(path)
        import pycdlib

        iso = pycdlib.PyCdlib()
        paths: set[str] = set()
        try:
            iso.open(str(path))
            try:
                bytes(iso.pvd.volume_identifier)
            except Exception as exc:
                raise ValueError(f"ISO 卷标无效：{exc}") from exc
            try:
                has_eltorito = iso.eltorito_boot_catalog is not None
            except Exception:
                has_eltorito = False
            for dirname, dirs, files in iso.walk(iso_path="/"):
                dirs[:] = [name for name in dirs if name not in {".", ".."}]
                for name in files:
                    paths.add(f"{dirname.rstrip('/')}/{name}".lower())
        finally:
            iso.close()
        boot_markers = (
            "bootmgr", "boot.wim", "boot.cfg", "grub", "isolinux", "vmlinuz",
            "linux", "bootx64.efi", "bootia32.efi", "ldlinux", "menu.c32",
        )
        bootable = has_eltorito or any(marker in item for item in paths for marker in boot_markers)
        result.update({
            "validation": "valid", "valid": True, "bootable": bootable,
            "message": "ISO 完整，可引导" if bootable else "ISO 完整，未发现可引导文件",
        })
    except Exception as exc:  # noqa: BLE001 - 校验失败需要返回明细
        result["message"] = f"ISO 校验失败：{exc}"
    return result


def detect_boot_strategy(os_family: str) -> str:
    """按 OS 家族决定引导策略；未知家族回退完整 ISO。"""
    family = _FAMILY_ALIASES.get(os_family, os_family)
    return _STRATEGY_BY_FAMILY.get(family, STRATEGY_FULL_ISO)


class ISOCatalog:
    """ISO 目录：注册 / 导入 / 查询 / 删除。

    单例式使用：``ISOCatalog()`` 直接构造即可（无状态，全部落库）。
    """

    def __init__(self) -> None:
        # 直启架构下 ISO 目录是唯一的源；``_images_root`` 仅为兼容旧代码保留
        self._iso_dir = eiso.iso_dir()
        self._images_root = image_versions.IMAGES_ROOT

    # ---------- 查询 ----------

    def list_isos(self) -> list[ISORecord]:
        return [ISORecord.from_row(r) for r in storage.list_pxe_isos()]

    def get(self, iso_id: int) -> ISORecord | None:
        row = storage.get_pxe_iso(iso_id)
        return ISORecord.from_row(row) if row else None

    def get_by_filename(self, filename: str) -> ISORecord | None:
        row = storage.get_pxe_iso_by_filename(filename)
        return ISORecord.from_row(row) if row else None

    # ---------- 注册 ----------

    def register_iso(
        self,
        iso_path: str | Path,
        source: str = "import",
        *,
        os_family: str = "",
        version: str = "",
        arch: str = "",
        display_name: str = "",
    ) -> ISORecord:
        """把 ISO 目录中的一个文件登记为目录条目（不提取，只算元数据）。"""
        path = Path(iso_path)
        iso_root = self._iso_dir.resolve()
        # 相对路径按 ISO 目录解析；绝对/已带目录前缀的直接规范化
        if not path.is_absolute():
            path = (self._iso_dir / path)
        path = path.resolve()
        #  containment：必须位于 ISO 目录内
        try:
            path.relative_to(iso_root)
        except ValueError as exc:
            raise ValueError(f"ISO 必须在 ISO 服务目录内: {path}") from exc
        if not path.is_file():
            raise FileNotFoundError(f"ISO 不存在: {path}")
        if path.suffix.lower() not in (".iso", ".img"):
            raise ValueError(f"仅支持 .iso/.img 文件: {path.name}")
        if path.stat().st_size <= 0:
            raise ValueError(f"ISO 文件为空: {path.name}")

        name = path.name
        existing = self.get_by_filename(name)
        metadata = analyze_iso_metadata(path)
        os_family = str(os_family or metadata["os_family"]).strip().lower()
        variant = metadata["os_variant"]
        version = str(version or metadata["version"]).strip()
        arch = str(arch or metadata["arch"]).strip().lower()
        data = {
            "filename": name,
            "display_name": str(display_name or _build_display_name(os_family, variant, version, arch)).strip(),
            "os_family": os_family,
            "os_variant": variant,
            "version": version,
            "arch": arch,
            "size_bytes": path.stat().st_size,
            "sha256": _sha256_of(path),
            "source": source,
            "boot_strategy": detect_boot_strategy(os_family),
            # 直启架构：登记即就绪。内核/initrd 由 eiso 按需读，
            # 没有"等解包完成"这个中间态了。
            "status": "ready",
            "error_msg": "",
        }
        if existing is not None:
            storage.update_pxe_iso(existing.id, data)
            rec = self.get(existing.id)
            assert rec is not None
            return rec
        new_id = storage.insert_pxe_iso(data)
        rec = self.get(new_id)
        assert rec is not None
        return rec

    def register_reference(
        self,
        source_path: str | Path,
        *,
        os_family: str = "",
        version: str = "",
        arch: str = "",
        display_name: str = "",
    ) -> ISORecord:
        """登记 ISO 目录之外的源文件，仅保存路径引用。"""
        source = Path(source_path).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(f"源 ISO 不存在：{source}")
        if source.suffix.lower() not in (".iso", ".img"):
            raise ValueError("仅支持 .iso/.img 文件")
        metadata = analyze_iso_metadata(source)
        filename = self._available_filename(source.name)
        data = {
            "filename": filename,
            "display_name": str(display_name or _build_display_name(
                str(os_family or metadata["os_family"]).lower(), metadata["os_variant"],
                str(version or metadata["version"]), str(arch or metadata["arch"]).lower(),
            )).strip(),
            "os_family": str(os_family or metadata["os_family"]).lower(),
            "os_variant": metadata["os_variant"],
            "version": str(version or metadata["version"]),
            "arch": str(arch or metadata["arch"]).lower(),
            "size_bytes": source.stat().st_size,
            "sha256": "", "source": "reference", "boot_strategy": "full-iso",
            "status": "ready", "error_msg": "",
        }
        record = self.get(self.insert_new(data))
        assert record is not None
        return record

    def register_pending(
        self,
        filename: str,
        size: int,
        *,
        os_family: str = "generic",
        version: str = "",
        arch: str = "x86_64",
        display_name: str = "",
    ) -> ISORecord:
        """为断点续传先建立占位记录。"""
        if Path(filename).name != filename or Path(filename).suffix.lower() not in (".iso", ".img"):
            raise ValueError("非法上传文件名")
        existing = self.get_by_filename(filename)
        if existing is not None and existing.status == "uploading":
            return existing
        data = {
            "filename": self._available_filename(filename),
            "display_name": display_name or filename,
            "os_family": os_family, "os_variant": "", "version": version,
            "arch": arch, "size_bytes": int(size or 0), "sha256": "",
            "source": "upload", "boot_strategy": "full-iso",
            "status": "uploading", "error_msg": "",
        }
        record = self.get(self.insert_new(data))
        assert record is not None
        return record

    def insert_new(self, data: dict[str, Any]) -> int:
        return storage.insert_pxe_iso(data)

    def _available_filename(self, filename: str) -> str:
        if self.get_by_filename(filename) is None and not (self._iso_dir / filename).exists():
            return filename
        stem, suffix = Path(filename).stem, Path(filename).suffix
        counter = 1
        while True:
            candidate = f"{stem}_{counter}{suffix}"
            if self.get_by_filename(candidate) is None and not (self._iso_dir / candidate).exists():
                return candidate
            counter += 1
    def scan_directory(self) -> list[ISORecord]:
        """扫描 ISO 目录：补录新文件，并清掉文件已不在磁盘上的幽灵记录。

        幽灵记录是"镜像分发配置"页出现 **Ubuntu Desktop 报错**一类现象的原因：
        ISO 被手工删掉/改名后，库里那一行还在，状态停留在 error/ready，
        页面照旧渲染它，于是一堆导不动的行和一堆对不上的分发源混在一起。
        这里按文件名对账，磁盘上没有的记录直接删（提取出来的目录一并清掉）。
        """
        added: list[ISORecord] = []
        removed: list[str] = []
        if not self._iso_dir.is_dir():
            return added
        on_disk = {path.name for path in sorted(self._iso_dir.iterdir())
                   if path.is_file() and path.suffix.lower() in (".iso", ".img")}
        for rec in self.list_isos():
            if rec.source == "reference":
                continue
            if rec.filename in on_disk:
                continue
            try:
                self.delete_iso(rec.id, cleanup_files=True)
                removed.append(rec.filename)
            except Exception as exc:  # noqa: BLE001 - 单条失败不阻塞扫描
                log.warning("清理幽灵 ISO 记录失败 %s: %s", rec.filename, exc)
        if removed:
            log.info("扫描时清理了 %d 条 ISO 文件已不存在的记录：%s",
                     len(removed), "、".join(removed))
        for name in sorted(on_disk):
            if self.get_by_filename(name) is not None:
                continue
            try:
                rec = self.register_iso(name, source="scan")
                added.append(rec)
            except Exception as exc:  # noqa: BLE001 - 单个文件失败不阻塞扫描
                log.warning("登记 ISO 失败 %s: %s", name, exc)
        return added

    def import_iso(self, iso_id: int) -> ISORecord:
        """把一条登记记录导入为就绪（直启架构：登记即就绪）。

        旧实现在这里做整盘解包（提取 kernel/initrd、建 casper 树、算
        tree_files/tree_bytes）；直启架构下内核与安装源由 eiso 按需读，
        "导入"只剩一件事：**文件还在磁盘上 → 标 ready**；
        文件没了 → 标 error 并写清原因（页面能看到，而不是假装就绪）。
        """
        rec = self.get(iso_id)
        if rec is None:
            raise KeyError(f"ISO 不存在: {iso_id}")
        path = self._iso_dir / rec.filename
        if path.is_file() and path.stat().st_size > 0:
            storage.update_pxe_iso(iso_id, {"status": "ready", "error_msg": ""})
        else:
            why = "文件不在磁盘上" if not path.is_file() else "文件大小为 0"
            storage.update_pxe_iso(
                iso_id, {"status": "error",
                         "error_msg": f"{why}：{path}（重新放入文件后再点导入）"})
        updated = self.get(iso_id)
        return updated

    def register_downloaded(self, filename: str) -> ISORecord | None:
        """镜像库下载完成后登记（直启架构无需提取，登记即可引导）。"""
        try:
            rec = self.get_by_filename(filename) or self.register_iso(
                filename, source="download")
            storage.update_pxe_iso(rec.id, {"status": "ready", "error_msg": ""})
            return rec
        except Exception as exc:  # noqa: BLE001 - 下载已完成，收尾失败只记日志
            log.warning("下载后处理 ISO 失败 %s: %s", filename, exc)
            return None

    def import_all_pending(self) -> list[ISORecord]:
        """把目录里 pending/error 的记录重新登记一遍并同步菜单模板。

        直启架构下"导入"只剩登记（内核/initrd 由 eiso 按需读），
        因此这里做的是重扫 + 标 ready + 同步模板。
        """
        self.scan_directory()
        results: list[ISORecord] = []
        for rec in self.list_isos():
            if rec.status in ("pending", "error"):
                storage.update_pxe_iso(rec.id, {"status": "ready", "error_msg": ""})
                updated = self.get(rec.id)
                if updated is not None:
                    results.append(updated)
        return results

    # ---------- 删除 ----------

    def delete_iso(self, iso_id: int, cleanup_files: bool = True) -> bool:
        """删除登记记录。

        ``cleanup_files`` 保留以兼容旧调用方；直启架构下 ISO 本身是唯一
        源文件，删记录**不删 ISO**（删原版镜像必须是显式操作）。
        """
        return storage.delete_pxe_iso(iso_id)

    # ---------- 供菜单渲染使用的辅助 ----------

    def ready_isos(self) -> list[ISORecord]:
        return [r for r in self.list_isos() if r.status == "ready"]

    def strategy_summary(self) -> dict[str, int]:
        """按 boot_strategy 统计 ready ISO 数量，供前端展示。"""
        out: dict[str, int] = {}
        for rec in self.ready_isos():
            key = rec.boot_strategy or STRATEGY_FULL_ISO
            out[key] = out.get(key, 0) + 1
        return out
