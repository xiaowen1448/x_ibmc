"""镜像库：本地目录配置、可用镜像列举、联网下载与手动下载。

与媒体服务的关系：
- 目录用同一个设置项（``media.iso_dir``，见 :mod:`xibmc.media`），不各存一份；
- 登记复用 :mod:`xibmc.imaging.iso_catalog`；
- 本模块只补三件现有代码没有的能力：内置官方下载源、服务端 URL 下载
  （带进度 / 取消）、把服务器本地路径的 ISO 收进镜像目录。

下载是**进程内单任务**（与引导文件下载
一致）：镜像动辄数 GB，并发下载会把磁盘和带宽打满，反而不利于批量装机。
"""

from __future__ import annotations

import logging
import json
import shutil
import os
import re
import threading
import time
import uuid
import urllib.parse
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any

from . import media as media_svc

log = logging.getLogger("xibmc.imagelib")

# 只允许这两种协议：file:// 会把服务器任意文件写进来，ftp:// 没有进度可控
_ALLOWED_SCHEMES = ("http", "https")
# 下载中的临时后缀：半成品不能被 ISO 目录扫描到
_PART_SUFFIX = ".part"
_MAX_NAME = 120
_CHUNK = 1024 * 256
_MANUAL_ENTRIES_KEY = "image.lib.entries"
_ISO_META_KEY = "imagelib.iso_metadata"

# 内置联网下载源。URL 指向各发行版官方 CDN；官方地址偶有变动，
# 现场取不到时用「自定义 URL」下载，或去官网复制最新链接。
IMAGE_SOURCES: list[dict[str, Any]] = [
    {
        "key": "ubuntu-24.04-live-server",
        "name": "Ubuntu Server 24.04 LTS (live server)",
        "os_family": "ubuntu",
        "version": "24.04",
        "arch": "amd64",
        "url": "https://releases.ubuntu.com/24.04/ubuntu-24.04-live-server-amd64.iso",
        "size_hint": "约 2.2 GB",
        "note": "官方 releases 源；国内慢可用镜像站替换",
    },
    {
        "key": "ubuntu-22.04-live-server",
        "name": "Ubuntu Server 22.04 LTS (live server)",
        "os_family": "ubuntu",
        "version": "22.04",
        "arch": "amd64",
        "url": "https://releases.ubuntu.com/22.04/ubuntu-22.04-live-server-amd64.iso",
        "size_hint": "约 1.8 GB",
        "note": "官方 releases 源",
    },
    {
        "key": "debian-12-netinst",
        "name": "Debian 12 (bookworm) netinst",
        "os_family": "debian",
        "version": "12",
        "arch": "amd64",
        "url": "https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/debian-12.0.0-amd64-netinst.iso",
        "size_hint": "约 630 MB",
        "note": "netinst 体积小，装机需连软件源",
    },
    {
        "key": "rocky-9-minimal",
        "name": "Rocky Linux 9 minimal",
        "os_family": "rocky",
        "version": "9",
        "arch": "x86_64",
        "url": "https://download.rockylinux.org/pub/rocky/9/isos/x86_64/Rocky-9-latest-x86_64-minimal.iso",
        "size_hint": "约 1.2 GB",
        "note": "官方 download.rockylinux.org",
    },
    {
        "key": "almalinux-9-minimal",
        "name": "AlmaLinux 9 minimal",
        "os_family": "alma",
        "version": "9",
        "arch": "x86_64",
        "url": "https://repo.almalinux.org/almalinux/9/isos/x86_64/AlmaLinux-9-latest-x86_64-minimal.iso",
        "size_hint": "约 1.1 GB",
        "note": "官方 repo.almalinux.org",
    },
    {
        "key": "openeuler-24.03-lts",
        "name": "openEuler 24.03 LTS",
        "os_family": "openeuler",
        "version": "24.03",
        "arch": "x86_64",
        "url": "https://repo.openeuler.org/openEuler-24.03-LTS/everything/x86_64/ISO/openEuler-24.03-LTS-x86_64-dvd.iso",
        "size_hint": "约 4.5 GB",
        "note": "官方 repo.openeuler.org",
    },
    {
        "key": "kylin-v10-sp3",
        "name": "Kylin Server V10 SP3",
        "os_family": "kylin",
        "version": "V10",
        "arch": "x86_64",
        "url": "https://www.kylinos.cn/scheme/2/1/Kylin-Server-V10-SP3-2403-Release-20240426-X86_64.iso",
        "size_hint": "约 5 GB",
        "note": "官网下载页取最新地址",
    },
]

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def list_sources() -> list[dict[str, Any]]:
    """内置下载源（原样返回，前端直接渲染）。"""
    return [dict(s) for s in IMAGE_SOURCES]


def source_by_key(key: str) -> dict[str, Any] | None:
    for src in IMAGE_SOURCES:
        if src["key"] == key:
            return dict(src)
    return None


# ------------------------------ 目录 ------------------------------

def image_dir() -> Path:
    """当前生效的镜像目录（与媒体设置共用同一个配置项）。"""
    return media_svc.iso_dir()


def set_image_dir(path: str) -> Path:
    """设置镜像目录；空串 = 恢复默认目录。"""
    text = str(path or "").strip()
    if text:
        p = Path(text).expanduser()
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ValueError(f"目录不可用：{exc}") from exc
        if not p.is_dir():
            raise ValueError(f"不是目录：{p}")
    from . import storage
    storage.set_setting(media_svc.SET_ISO_DIR, text)
    return image_dir()


def list_dir_files() -> list[dict[str, Any]]:
    """镜像目录里的文件（含未登记的），带 ISO 目录登记状态。"""
    from .imaging import iso_catalog
    from . import iso_upload

    directory = image_dir()
    catalog = {r.filename: r for r in iso_catalog.ISOCatalog().list_isos()}
    metadata_map = _iso_metadata_map()
    upload_tasks: dict[int, dict[str, Any]] = {}
    for task in iso_upload._tasks().values():
        upload_tasks[int(task.get("iso_id") or 0)] = {
            **iso_upload._public(task),
        }
    download = download_manager().state()
    if download.get("iso_id"):
        download_status = str(download.get("status") or "uploading")
        upload_tasks[int(download["iso_id"])] = {
            "id": "download", "offset": int(download.get("received") or 0),
            "size": int(download.get("total") or 0),
            "percent": int(download.get("percent") or 0),
            "speed": int(download.get("speed") or 0),
            "kind": "url-download",
            "status": "uploading" if download_status == "downloading" else download_status,
            "error": download.get("error") or "",
        }
    names = {path.name for path in directory.iterdir() if path.is_file()} if directory.is_dir() else set()
    names.update(catalog)
    out: list[dict[str, Any]] = []
    for name in sorted(names):
        path = directory / name
        if name.startswith(".") or path.suffix.lower() not in (".iso", ".img") or name.endswith(_PART_SUFFIX):
            continue
        try:
            stat = path.stat()
        except OSError:
            stat = None
        rec = catalog.get(path.name)
        meta = metadata_map.get(str(rec.id), {}) if rec else {}
        upload = upload_tasks.get(rec.id) if rec else None
        source_path = str(meta.get("source_path") or "")
        source_url = str(meta.get("source_url") or "")
        if rec and not upload and source_url:
            part = directory / f"{name}{_PART_SUFFIX}"
            if part.is_file():
                received = part.stat().st_size
                total = int(meta.get("download_total") or rec.size_bytes or 0)
                if not total:
                    try:
                        request = urllib.request.Request(source_url, method="HEAD")
                        with urllib.request.urlopen(request, timeout=5) as response:
                            total = int(response.headers.get("Content-Length") or 0)
                    except Exception:
                        total = 0
                    if total:
                        set_iso_metadata(rec.id, {"download_total": total})
                upload = {
                    "id": "download", "kind": "url-download", "status": "paused",
                    "offset": received, "received": received, "size": total, "total": total,
                    "percent": int(received * 100 / total) if total else 0,
                    "speed": 0, "eta_seconds": 0, "error": "",
                }
        source_stat = Path(source_path).stat() if source_path and Path(source_path).is_file() else None
        validation = meta.get("validation") or "unknown"
        validation_message = meta.get("message") or ""
        if source_path and source_stat is None:
            validation = "missing"
            validation_message = f"源文件不存在：{source_path}"
        size = stat.st_size if stat else int(source_stat.st_size if source_stat else rec.size_bytes if rec else 0)
        if stat is None and rec is None:
            continue
        out.append({
            "name": path.name,
            "size": size,
            "modified": int((stat or source_stat).st_mtime) if stat or source_stat else 0,
            "registered": rec is not None,
            "iso_id": rec.id if rec else None,
            "status": rec.status if rec else "unregistered",
            "os_family": rec.os_family if rec else "",
            "display_name": rec.display_name if rec else "",
            "version": rec.version if rec else "",
            "arch": rec.arch if rec else "",
            "boot_strategy": rec.boot_strategy if rec else "",
            "storage_mode": meta.get("storage_mode") or ("reference" if rec and rec.source == "reference" else "copy"),
            "source_path": source_path,
            "source_url": source_url,
            "validation": validation,
            "valid": meta.get("valid"),
            "bootable": meta.get("bootable"),
            "validation_message": validation_message,
            "upload": upload,
            "note": image_note(rec.id) if rec else "",
        })
    return out


def _manual_entries() -> list[dict[str, Any]]:
    from . import storage

    try:
        items = json.loads(storage.get_setting(_MANUAL_ENTRIES_KEY, "[]"))
    except (TypeError, ValueError):
        return []
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def list_entries() -> list[dict[str, Any]]:
    entries = [
        {
            "id": item.get("id") or "",
            "name": item.get("name") or "",
            "os_family": item.get("os_family") or "",
            "version": item.get("version") or "",
            "arch": item.get("arch") or "",
            "size": 0,
            "status": "configured",
            "source": "manual",
            "iso_id": None,
            "created_at": item.get("created_at") or 0,
            "note": item.get("note") or "",
        }
        for item in _manual_entries()
    ]
    entries.extend({
        "id": f"file:{item.get('iso_id') or item.get('name')}",
        "name": item.get("display_name") or item.get("name") or "",
        "filename": item.get("name") or "",
        "url": media_svc.iso_url(item.get("name")) if item.get("iso_id") else "",
        "os_family": item.get("os_family") or "",
        "version": item.get("version") or "",
        "arch": item.get("arch") or "",
        "size": item.get("size") or 0,
        "status": item.get("status") or "unregistered",
        "storage_mode": item.get("storage_mode") or "copy",
        "source_path": item.get("source_path") or "",
        "local_path": item.get("source_path") or str((image_dir() / item["name"]).resolve()),
        "source_url": item.get("source_url") or "",
        "validation": item.get("validation") or "unknown",
        "valid": item.get("valid"),
        "bootable": item.get("bootable"),
        "validation_message": item.get("validation_message") or "",
        "upload": item.get("upload"),
        "source": "file",
        "iso_id": item.get("iso_id"),
        "created_at": item.get("modified") or 0,
        "note": item.get("note") or "",
    } for item in list_dir_files() if item.get("iso_id"))
    return sorted(entries, key=lambda item: item.get("created_at") or 0, reverse=True)


def add_image_entry(payload: dict[str, Any]) -> dict[str, Any]:
    from . import storage

    os_family = str((payload or {}).get("os_family") or "").strip().lower()
    version = str((payload or {}).get("version") or "").strip()
    arch = str((payload or {}).get("arch") or "").strip().lower()
    if not os_family:
        raise ValueError("请选择系统类型")
    if not version:
        raise ValueError("请填写系统版本")
    if not arch:
        raise ValueError("请选择系统架构")
    labels = {
        "ubuntu": "Ubuntu", "debian": "Debian", "rocky": "Rocky Linux",
        "alma": "AlmaLinux", "openeuler": "openEuler", "kylin": "Kylin",
        "windows": "Windows", "esxi": "VMware ESXi", "generic": "Linux",
    }
    item = {
        "id": f"manual-{uuid.uuid4().hex[:12]}",
        "name": str((payload or {}).get("name") or f"{labels.get(os_family, os_family)} {version} {arch}").strip(),
        "os_family": os_family,
        "version": version,
        "arch": arch,
        "note": str((payload or {}).get("note") or "").strip(),
        "created_at": time.time(),
    }
    items = _manual_entries()
    items.insert(0, item)
    storage.set_setting(_MANUAL_ENTRIES_KEY, json.dumps(items[:500], ensure_ascii=False))
    return item


_NOTE_KEY = "imagelib.iso_notes"


def _iso_metadata_map() -> dict[str, dict[str, Any]]:
    from . import storage
    try:
        value = json.loads(storage.get_setting(_ISO_META_KEY, "{}"))
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def iso_metadata(iso_id: int) -> dict[str, Any]:
    return dict(_iso_metadata_map().get(str(iso_id)) or {})


def set_iso_metadata(iso_id: int, values: dict[str, Any]) -> None:
    from . import storage
    metadata = _iso_metadata_map()
    current = metadata.get(str(iso_id)) or {}
    current.update(values)
    metadata[str(iso_id)] = current
    storage.set_setting(_ISO_META_KEY, json.dumps(metadata, ensure_ascii=False))


def resolve_iso_path(iso_id: int) -> Path:
    from .imaging.iso_catalog import ISOCatalog
    record = ISOCatalog().get(iso_id)
    if record is None:
        raise FileNotFoundError(f"ISO 记录不存在：{iso_id}")
    source = iso_metadata(iso_id).get("source_path")
    return Path(source).expanduser().resolve() if source else image_dir() / record.filename


def validate_iso_record(iso_id: int) -> dict[str, Any]:
    from .imaging.iso_catalog import ISOCatalog, validate_iso_file
    from . import iso_upload
    catalog = ISOCatalog()
    record = catalog.get(iso_id)
    if record is None:
        return {"validation": "missing", "message": "ISO 记录不存在"}
    if record.status == "uploading" or any(
        int(task.get("iso_id") or 0) == iso_id and task.get("status") == "uploading"
        for task in iso_upload._tasks().values()
    ):
        result = {"validation": "pending", "message": "等待上传", "valid": None, "bootable": None}
        set_iso_metadata(iso_id, result)
        return result
    set_iso_metadata(iso_id, {"validation": "pending", "message": "正在后台校验"})
    result = validate_iso_file(resolve_iso_path(iso_id))
    result["checked_at"] = time.time()
    set_iso_metadata(iso_id, result)
    storage_update = {
        "status": "ready" if result.get("valid") else "error",
        "error_msg": "" if result.get("valid") else result.get("message", "校验失败"),
        "sha256": result.get("sha256") or record.sha256,
    }
    from . import storage
    storage.update_pxe_iso(iso_id, storage_update)
    return result


def image_note(iso_id: int | None) -> str:
    if not iso_id:
        return ""
    from . import storage
    try:
        notes = json.loads(storage.get_setting(_NOTE_KEY, "{}"))
    except (TypeError, ValueError):
        return ""
    return str(notes.get(str(iso_id)) or "") if isinstance(notes, dict) else ""


def set_image_note(iso_id: int, note: str) -> None:
    from . import storage
    try:
        notes = json.loads(storage.get_setting(_NOTE_KEY, "{}"))
    except (TypeError, ValueError):
        notes = {}
    if not isinstance(notes, dict):
        notes = {}
    text = str(note or "").strip()
    if text:
        notes[str(iso_id)] = text
    else:
        notes.pop(str(iso_id), None)
    storage.set_setting(_NOTE_KEY, json.dumps(notes, ensure_ascii=False))


def import_local_directory(directory: str) -> dict[str, Any]:
    source = Path(directory).expanduser().resolve()
    if not source.is_dir():
        raise ValueError(f"目录不存在：{source}")
    target = image_dir().resolve()
    target.mkdir(parents=True, exist_ok=True)
    from .imaging.iso_catalog import ISOCatalog
    catalog = ISOCatalog()
    imported, skipped, errors = [], [], []
    for path in sorted(source.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in (".iso", ".img") or path.name.endswith(_PART_SUFFIX):
            continue
        destination = target / path.name
        try:
            if destination.exists():
                if destination.stat().st_size == path.stat().st_size:
                    skipped.append(path.name)
                    continue
                stem, suffix = destination.stem, destination.suffix
                counter = 1
                while destination.exists():
                    destination = target / f"{stem}_{counter}{suffix}"
                    counter += 1
            shutil.copy2(path, destination)
            imported.append(catalog.register_iso(destination, source="local-import").to_dict())
        except (OSError, ValueError) as exc:
            errors.append(f"{path.name}: {exc}")
    return {"imported": imported, "skipped": skipped, "errors": errors}


def analyze_local_isos(directory: str = "", paths: list[str] | None = None) -> dict[str, Any]:
    """逐个分析服务器本地 ISO，供新增镜像草稿使用。"""
    from .imaging.iso_catalog import analyze_iso_metadata

    candidates: list[Path] = []
    if directory.strip():
        source = Path(directory).expanduser().resolve()
        if not source.is_dir():
            raise ValueError(f"目录不存在：{source}")
        candidates.extend(sorted(source.rglob("*")))
    for raw_path in paths or []:
        candidates.append(Path(raw_path).expanduser().resolve())

    items: list[dict[str, Any]] = []
    errors: list[str] = []
    seen: set[str] = set()
    for path in candidates:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        if not path.is_file() or path.suffix.lower() not in (".iso", ".img") or path.name.endswith(_PART_SUFFIX):
            continue
        try:
            metadata = analyze_iso_metadata(path)
            items.append({"source_path": str(path), **metadata})
        except Exception as exc:  # noqa: BLE001 - 单个文件失败不中断整批分析
            errors.append(f"{path.name}: {exc}")
    if not candidates:
        raise ValueError("请选择 ISO 文件或输入包含 ISO 的文件夹路径")
    return {"items": items, "errors": errors}


def build_image_name(os_family: str, version: str, arch: str) -> str:
    labels = {
        "ubuntu": "Ubuntu", "debian": "Debian", "centos": "CentOS",
        "rocky": "Rocky Linux", "alma": "AlmaLinux", "fedora": "Fedora",
        "openeuler": "openEuler", "kylin": "Kylin", "windows": "Windows",
        "esxi": "VMware ESXi", "generic": "Linux",
    }
    family = str(os_family or "").strip().lower()
    return " ".join(part for part in (
        labels.get(family, family.title() or "Linux"), str(version or "").strip(),
        str(arch or "").strip()) if part)

def register_local_isos(items: list[dict[str, Any]]) -> dict[str, Any]:
    """逐条登记已确认的镜像，返回成功和失败明细。"""
    from .imaging.iso_catalog import ISOCatalog

    if not items:
        raise ValueError("没有可登记的镜像")
    catalog = ISOCatalog()
    imported: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    validate_ids: list[int] = []
    pending_names: set[str] = set()
    for index, item in enumerate(items, start=1):
        filename = str(item.get("filename") or "").strip()
        source_path = str(item.get("source_path") or "").strip()
        label = filename or Path(source_path).name or f"第 {index} 项"
        try:
            storage_mode = str(item.get("storage_mode") or ("copy" if not source_path else "reference")).lower()
            if source_path:
                source = Path(source_path).expanduser().resolve()
                if storage_mode == "reference":
                    record = catalog.register_reference(
                        source,
                        os_family=str(item.get("os_family") or ""),
                        version=str(item.get("version") or ""),
                        arch=str(item.get("arch") or ""),
                        display_name=str(item.get("display_name") or ""),
                    )
                    set_iso_metadata(record.id, {
                        "source_path": str(source), "storage_mode": "reference",
                        "validation": "pending", "message": "等待后台校验",
                    })
                    set_image_note(record.id, str(item.get("note") or ""))
                    imported.append(record.to_dict())
                    validate_ids.append(record.id)
                    continue
                if source.is_relative_to(image_dir().resolve()):
                    filename = source.name
                else:
                    copied = media_svc.copy_local_iso_to_service(source_path)
                    filename = str(copied["name"])
            if not filename:
                raise ValueError("缺少已上传或已复制的文件名")
            if item.get("pending_upload"):
                if filename in pending_names:
                    filename = catalog._available_filename(filename)
                pending_names.add(filename)
                record = catalog.register_pending(
                    filename, int(item.get("size") or 0),
                    os_family=str(item.get("os_family") or "generic"),
                    version=str(item.get("version") or ""),
                    arch=str(item.get("arch") or "x86_64"),
                    display_name=str(item.get("display_name") or ""),
                )
                set_iso_metadata(record.id, {
                    "storage_mode": "copy", "validation": "pending",
                    "message": "等待上传", "source_path": "",
                    "source_url": str(item.get("source_url") or ""),
                })
            else:
                record = catalog.register_iso(
                    filename,
                    source="local-upload" if not source_path else "local-import",
                    os_family=str(item.get("os_family") or ""),
                    version=str(item.get("version") or ""),
                    arch=str(item.get("arch") or ""),
                    display_name=str(item.get("display_name") or ""),
                )
                set_iso_metadata(record.id, {
                    "storage_mode": "copy", "source_path": "",
                    "source_url": str(item.get("source_url") or ""),
                    "validation": "pending", "message": "等待后台校验",
                })
                validate_ids.append(record.id)
            set_image_note(record.id, str(item.get("note") or ""))
            imported.append(record.to_dict())
        except Exception as exc:  # noqa: BLE001 - 单条失败不中断批量登记
            errors.append({"name": label, "error": str(exc)})
    return {"items": imported, "errors": errors, "validate_ids": validate_ids}


def delete_image_entry(entry_id: str) -> bool:
    from . import storage

    items = _manual_entries()
    remaining = [item for item in items if item.get("id") != entry_id]
    if len(remaining) == len(items):
        return False
    storage.set_setting(_MANUAL_ENTRIES_KEY, json.dumps(remaining, ensure_ascii=False))
    return True


# ------------------------------ 下载 ------------------------------

class DownloadManager:
    """进程内单任务下载：进度 / 速度 / 取消。"""

    _STATE_KEY = "imagelib.download_state"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._pause = threading.Event()
        self._thread: threading.Thread | None = None
        self._state: dict[str, Any] = self._load_state()
        self._last_persist = 0.0

    def _load_state(self) -> dict[str, Any]:
        from . import storage
        try:
            state = json.loads(storage.get_setting(self._STATE_KEY, "{}"))
        except (TypeError, ValueError):
            state = {}
        if not isinstance(state, dict) or not state.get("iso_id"):
            return self._idle()
        if state.get("status") == "downloading":
            state.update(status="paused", speed=0)
        return {**self._idle(), **state}

    def _persist(self) -> None:
        from . import storage
        storage.set_setting(self._STATE_KEY, json.dumps(self._state, ensure_ascii=False))

    @staticmethod
    def _idle() -> dict[str, Any]:
        return {
            "busy": False, "status": "idle", "url": "", "filename": "",
            "iso_id": 0,
            "received": 0, "total": 0, "percent": 0, "speed": 0,
            "error": "", "started_at": 0, "finished_at": 0,
        }

    def state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def start(self, url: str, filename: str = "", iso_id: int = 0) -> dict[str, Any]:
        """开始下载；返回当前状态。已有任务 → 抛 RuntimeError。"""
        url = str(url or "").strip()
        if not url:
            raise ValueError("下载地址不能为空")
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
            raise ValueError(f"仅支持 http/https 下载地址，当前是 {parsed.scheme or '未指定'}")
        if not parsed.netloc:
            raise ValueError("下载地址缺少主机名")
        if not re.search(r"\.(iso|img)$", parsed.path, re.IGNORECASE):
            raise ValueError("URL无效：仅支持 .iso 或 .img 直链")

        name = self._safe_name(filename or parsed.path)
        directory = image_dir()
        target = directory / name
        if target.exists():
            raise ValueError(f"镜像已存在：{name}（如需重下请先删除）")
        part = target.with_name(target.name + _PART_SUFFIX)
        resume_offset = part.stat().st_size if part.is_file() else 0

        with self._lock:
            if self._state.get("busy"):
                raise RuntimeError("已有下载任务在进行中")
            self._cancel.clear()
            self._pause.clear()
            self._state = {
                "busy": True, "status": "downloading", "url": url, "filename": name,
                "iso_id": int(iso_id or 0),
                "received": resume_offset, "total": 0, "percent": 0, "speed": 0,
                "error": "", "started_at": time.time(), "finished_at": 0,
            }
            thread = threading.Thread(target=self._run, args=(url, target, int(iso_id or 0), resume_offset),
                                      name=f"imagelib-{name}", daemon=True)
            self._thread = thread
        thread.start()
        return self.state()

    def cancel(self) -> dict[str, Any]:
        with self._lock:
            if not self._state.get("busy"):
                return dict(self._state)
            self._cancel.set()
        return self.state()

    def pause(self) -> dict[str, Any]:
        with self._lock:
            if not self._state.get("busy") or self._state.get("status") != "downloading":
                raise RuntimeError("当前没有可暂停的下载任务")
            self._pause.set()
            self._state["status"] = "paused"
            self._state["speed"] = 0
            self._persist()
            return dict(self._state)

    def resume(self) -> dict[str, Any]:
        with self._lock:
            if not self._state.get("busy") or self._state.get("status") != "paused":
                raise RuntimeError("当前没有可继续的下载任务")
            if not self._thread or not self._thread.is_alive():
                url = self._state.get("url") or ""
                filename = self._state.get("filename") or ""
                iso_id = int(self._state.get("iso_id") or 0)
                self._state = self._idle()
                self._persist()
            else:
                self._pause.clear()
                self._state["status"] = "downloading"
                self._state["speed"] = 0
                self._persist()
                return dict(self._state)
        return self.start(url, filename, iso_id)

    # ---------- 内部 ----------

    @staticmethod
    def _safe_name(raw: str) -> str:
        """从 URL 路径或用户输入派生安全的文件名。"""
        text = str(raw or "").strip()
        text = urllib.parse.unquote(text.split("?")[0].split("#")[0])
        name = Path(text.replace("\\", "/")).name
        name = _SAFE_NAME.sub("_", name).strip("._-")
        if not name:
            raise ValueError("无法从下载地址推断文件名，请手动填写")
        if name.endswith(_PART_SUFFIX):
            name = name[: -len(_PART_SUFFIX)]
        if not name.lower().endswith((".iso", ".img")):
            name = f"{name}.iso"
        return name[:_MAX_NAME]

    @staticmethod
    def _finalize(filename: str, iso_id: int = 0) -> None:
        """下载收尾：登记进 ISO 目录（见 ISOCatalog.register_downloaded）。"""
        from .imaging.iso_catalog import ISOCatalog
        record = ISOCatalog().register_iso(filename, source="download")
        if record is not None:
            set_iso_metadata(record.id, {
                "storage_mode": "copy", "source_path": "",
                "validation": "pending", "message": "等待后台校验",
            })
            validate_iso_record(record.id)

    def _run(self, url: str, target: Path, iso_id: int = 0, resume_offset: int = 0) -> None:
        part = target.with_name(target.name + _PART_SUFFIX)
        received = int(resume_offset or 0)
        try:
            headers = {"User-Agent": "x_ibmc/imagelib"}
            if resume_offset:
                headers["Range"] = f"bytes={resume_offset}-"
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=30) as resp:
                content_range = resp.headers.get("Content-Range") or ""
                if resume_offset and resp.status != 206:
                    resume_offset = 0
                    received = 0
                    with self._lock:
                        self._state["received"] = 0
                if content_range:
                    total = int(content_range.rsplit("/", 1)[-1])
                else:
                    total = int(resp.headers.get("Content-Length") or 0) + resume_offset
                with self._lock:
                    self._state["total"] = total
                with open(part, "r+b" if resume_offset else "wb") as fh:
                    if resume_offset:
                        fh.seek(resume_offset)
                    else:
                        fh.truncate(0)
                    self._read_download(resp, fh, total)
                    received = int(self._state["received"])
            if self._cancel.is_set():
                raise RuntimeError("已取消")
            if received <= 0:
                raise RuntimeError("下载到 0 字节，地址可能无效")
            os.replace(part, target)
            with self._lock:
                self._state.update({"busy": False, "status": "done", "percent": 100,
                                    "received": received, "finished_at": time.time()})
                self._persist()
            log.info("镜像下载完成：%s（%d 字节）", target.name, received)
            # 下载回来的 ISO 就是完整的本地安装源：登记进目录即就绪
            # （内核/安装源由 eiso 按需读，无需解包），菜单随后自动带上它。
            self._finalize(target.name, iso_id)
        except Exception as exc:  # noqa: BLE001 - 状态里要能读出失败原因
            try:
                if str(exc) == "已取消" and part.exists():
                    part.unlink()
            except OSError:
                pass
            with self._lock:
                self._state.update({"busy": False, "status": "error",
                                    "error": str(exc), "finished_at": time.time()})
                self._persist()
            if iso_id:
                from . import storage
                storage.update_pxe_iso(iso_id, {"status": "error", "error_msg": str(exc)})
                set_iso_metadata(iso_id, {
                    "validation": "invalid", "valid": False, "bootable": False,
                    "message": f"下载失败：{exc}",
                })
            log.warning("镜像下载失败 %s：%s", url, exc)

    def _read_download(self, response: Any, handle: Any, total: int) -> None:
        samples: deque[tuple[float, int]] = deque()
        received = int(self._state["received"])
        samples.append((time.monotonic(), received))
        while True:
            if self._cancel.is_set():
                raise RuntimeError("已取消")
            paused = False
            while self._pause.is_set() and not self._cancel.is_set():
                paused = True
                time.sleep(0.1)
            if self._cancel.is_set():
                raise RuntimeError("已取消")
            if paused:
                samples.clear()
                samples.append((time.monotonic(), received))
            chunk = response.read(_CHUNK)
            if not chunk:
                break
            paused = False
            while self._pause.is_set() and not self._cancel.is_set():
                paused = True
                time.sleep(0.1)
            if self._cancel.is_set():
                raise RuntimeError("已取消")
            handle.write(chunk)
            handle.flush()
            received += len(chunk)
            now = time.monotonic()
            if paused:
                samples.clear()
                samples.append((now, received))
                speed = 0
            else:
                samples.append((now, received))
                cutoff = now - 2
                while len(samples) > 1 and samples[0][0] < cutoff:
                    samples.popleft()
                elapsed = max(now - samples[0][0], 0.001)
                speed = int((received - samples[0][1]) / elapsed)
            with self._lock:
                self._state["received"] = received
                self._state["total"] = total
                self._state["percent"] = int(received * 100 / total) if total else 0
                self._state["speed"] = speed
                persist_now = time.time()
                if persist_now - self._last_persist >= 2:
                    self._last_persist = persist_now
                    self._persist()


_manager = DownloadManager()


def download_manager() -> DownloadManager:
    return _manager


def start_download(url: str, filename: str = "", iso_id: int = 0) -> dict[str, Any]:
    return _manager.start(url, filename, iso_id)


def download_state() -> dict[str, Any]:
    return _manager.state()


def cancel_download() -> dict[str, Any]:
    return _manager.cancel()


def pause_download() -> dict[str, Any]:
    return _manager.pause()


def resume_download() -> dict[str, Any]:
    return _manager.resume()
