"""压力测试工具源代码导入与管理。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tarfile
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from . import config, storage

_KEY = "stress.sources"
_ROOT = config.STRESS_SOURCE_ROOT
_UPLOAD_ROOT = config.STRESS_UPLOAD_ROOT
_LOCK = threading.RLock()
_DOWNLOAD_EVENTS: dict[str, threading.Event] = {}
VALID_KINDS = {"x86cpu", "armcpu", "memory", "disk", "nvidia_gpu", "ascend_gpu"}


def normalize_kinds(kinds: list[str] | None, name: str = "") -> list[str]:
    normalized: list[str] = []
    for kind in kinds or []:
        if kind == "gpu":
            kind = "ascend_gpu" if re.search(r"ascend|npu|atlas", name, re.IGNORECASE) else "nvidia_gpu"
        if kind in VALID_KINDS and kind not in normalized:
            normalized.append(kind)
    return normalized


def infer_source_kinds(name: str) -> list[str]:
    lowered = (name or "").lower()
    if "stress-ng" in lowered:
        return ["x86cpu", "armcpu", "memory", "disk"]
    if "gpu-burn" in lowered or "gpu_burn" in lowered:
        return ["nvidia_gpu"]
    if "fio" in lowered:
        return ["disk"]
    return []


def infer_source_profile(name: str) -> dict[str, Any]:
    lowered = (name or "").lower()
    if "stress-ng" in lowered:
        return {
            "kinds": ["x86cpu", "armcpu", "memory", "disk"],
            "system_types": ["linux", "openeuler", "kylin", "ubuntu", "centos", "redhat"],
            "dependencies": "gcc, make",
            "build_command": "make -j$(nproc) -C {source} && cp {source}/stress-ng {tool}",
            "kind_commands": {
                "x86cpu": "{tool} --cpu {workers} --cpu-load {percent} --cpu-method {method} --timeout {duration}s --metrics-brief --nice 19",
                "armcpu": "{tool} --cpu {workers} --cpu-load {percent} --cpu-method {method} --timeout {duration}s --metrics-brief --nice 19",
                "memory": "{tool} --vm 1 --vm-bytes {percent}% --vm-method write --timeout {duration}s --metrics-brief --nice 19",
                "disk": "{tool} --hdd 1 --hdd-bytes 1G --timeout {duration}s --metrics-brief --nice 19",
            },
            "result_fields": ["exit_code", "output"],
        }
    if "gpu-burn" in lowered or "gpu_burn" in lowered:
        return {
            "kinds": ["nvidia_gpu"],
            "system_types": ["linux"],
            "dependencies": "gcc, g++, make, CUDA Toolkit (nvcc)",
            "build_command": "make -j$(nproc) -C {source} && cp {source}/gpu_burn {tool}",
            "kind_commands": {"nvidia_gpu": "{tool} -d {duration}"},
            "result_fields": ["exit_code", "output"],
        }
    if "fio" in lowered:
        return {
            "kinds": ["disk"],
            "system_types": ["linux", "openeuler", "kylin", "ubuntu", "centos", "redhat"],
            "dependencies": "gcc, make, python3",
            "build_command": "sed -i 's/\\r$//' {source}/configure {source}/FIO-VERSION-GEN && chmod +x {source}/configure {source}/FIO-VERSION-GEN && cd {source} && bash ./configure && make -j$(nproc) && cp {source}/fio {tool}",
            "kind_commands": {
                "disk": "{tool} --name=stress --filename=/root/xibmc-fio-{kind}.dat --size=1G --rw=write --bs=1M --ioengine=sync --time_based --runtime={duration} --group_reporting",
            },
            "result_fields": ["exit_code", "output"],
        }
    return {"kinds": [], "system_types": ["linux"], "dependencies": "", "build_command": "", "kind_commands": {}, "result_fields": ["exit_code", "output"]}


def _load() -> list[dict[str, Any]]:
    try:
        items = json.loads(storage.get_setting(_KEY, "[]"))
    except (TypeError, ValueError):
        return []
    if not isinstance(items, list):
        return []
    migrated = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item["kinds"] = normalize_kinds(item.get("kinds") or [], item.get("name") or "")
        commands = item.get("kind_commands") or {}
        if "gpu" in commands and "nvidia_gpu" not in commands:
            commands["nvidia_gpu"] = commands.pop("gpu")
            item["kind_commands"] = commands
        if item.get("type") == "local":
            item["type"] = "folder"
        item.setdefault("artifact_type", "archive" if item.get("type") == "archive" else "source")
        item.setdefault("architectures", [])
        if item.get("type") == "url":
            item.setdefault("status", "success" if item.get("path") and Path(item["path"]).exists() else "error")
            if item.get("status") == "downloading":
                item["status"] = "paused"
        else:
            item.setdefault("status", "success")
        item.setdefault("progress", 100 if item.get("status") == "success" else 0)
        item.setdefault("filename", Path(item.get("location") or "").name if item.get("type") == "url" else "")
        migrated.append(item)
    return migrated


def _save(items: list[dict[str, Any]]) -> None:
    storage.set_setting(_KEY, json.dumps(items, ensure_ascii=False))


def list_sources() -> list[dict[str, Any]]:
    with _LOCK:
        return [_public(item) for item in _load()]


def get_source(source_id: str) -> dict[str, Any] | None:
    with _LOCK:
        item = next((entry for entry in _load() if entry.get("id") == source_id), None)
        return _internal(item) if item else None


def _public(item: dict[str, Any]) -> dict[str, Any]:
    profile = infer_source_profile(item.get("name") or "")
    dependencies = item.get("dependencies") or profile["dependencies"]
    return {
        "id": item.get("id") or "",
        "name": item.get("name") or "",
        "type": item.get("type") or "",
        "location": item.get("location") or "" if item.get("type") in ("git", "url") else "",
        "artifact_type": item.get("artifact_type") or ("archive" if item.get("type") == "archive" else "source"),
        "architectures": item.get("architectures") or [],
        "status": item.get("status") or "success",
        "progress": int(item.get("progress") or 0),
        "filename": item.get("filename") or "",
        "error": item.get("error") or "",
        "available": (item.get("status") or "success") == "success",
        "file_count": int(item.get("file_count") or 0),
        "size_bytes": int(item.get("size_bytes") or 0),
        "kinds": normalize_kinds(item.get("kinds") or profile["kinds"], item.get("name") or ""),
        "system_types": item.get("system_types") or profile["system_types"],
        "dependencies": dependencies,
        "dependency_status": _dependency_status(dependencies),
        "build_command": item.get("build_command") or profile["build_command"],
        "kind_commands": item.get("kind_commands") or profile["kind_commands"],
        "result_fields": item.get("result_fields") or profile["result_fields"],
        "created_at": item.get("created_at") or 0,
        "precompiled": precompiled_files(item.get("id") or ""),
    }


def _dependency_status(dependencies: str) -> list[dict[str, Any]]:
    result = []
    for value in str(dependencies or "").replace("，", ",").split(","):
        name = value.strip()
        if not name:
            continue
        lowered = name.lower()
        executable = ""
        if lowered in ("gcc", "g++", "make", "python3", "nvcc"):
            executable = lowered
        configured = bool(shutil.which(executable)) if executable else None
        detail = ""
        if "cuda" in lowered:
            candidates = []
            if os.environ.get("CUDA_PATH"):
                candidates.append(Path(os.environ["CUDA_PATH"]) / "bin" / "nvcc")
            candidates += list(Path("/usr/local").glob("cuda*/bin/nvcc"))
            candidates += list(Path("C:/Program Files/NVIDIA GPU Computing Toolkit/CUDA").glob("v*/bin/nvcc.exe"))
            found = next((path for path in candidates if path.is_file()), None)
            configured = found is not None
            detail = str(found) if found else "未检测到 nvcc，请安装 CUDA Toolkit 或配置 PATH"
        result.append({"name": name, "configured": configured, "detail": detail})
    return result


def _internal(item: dict[str, Any]) -> dict[str, Any]:
    result = dict(item)
    result["path"] = str(item.get("path") or "")
    return result


def target_platform(transport: Any) -> dict[str, str]:
    result = transport.run("(. /etc/os-release; printf '%s\\n' \"${ID:-unknown}\" \"${VERSION_ID:-unknown}\"); uname -m", timeout=20)
    values = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    family = values[0] if values else "unknown"
    version = values[1] if len(values) > 1 else "unknown"
    arch = values[-1] if values else "unknown"
    return {"os_family": family, "os_version": version, "arch": arch}


def _platform_dir(source_id: str, platform: dict[str, str]) -> Path:
    parts = [str(platform.get(key) or "unknown") for key in ("os_family", "os_version", "arch")]
    return _ROOT / "precompiled" / source_id / Path(*parts)


def precompiled_files(source_id: str) -> list[dict[str, Any]]:
    root = _ROOT / "precompiled" / source_id
    if not root.is_dir():
        return []
    files = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name.endswith(".meta.json"):
            continue
        metadata_path = path.with_name(f"{path.name}.meta.json")
        if not metadata_path.is_file():
            continue
        try:
            meta = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        binary = Path(meta.get("path") or "")
        if binary.is_file():
            files.append({**meta, "path": str(binary), "size_bytes": binary.stat().st_size})
    return files


def find_precompiled(source_id: str, platform: dict[str, str], binary_name: str) -> dict[str, Any] | None:
    for item in precompiled_files(source_id):
        if item.get("binary_name") == binary_name and all(item.get(key) == platform.get(key) for key in ("os_family", "os_version", "arch")):
            return item
    return None


def save_precompiled(source_id: str, transport: Any, remote_path: str, binary_name: str, platform: dict[str, str]) -> dict[str, Any]:
    from .logpull.transports import RemoteFile
    directory = _platform_dir(source_id, platform)
    directory.mkdir(parents=True, exist_ok=True)
    local = directory / binary_name
    transport.fetch(RemoteFile(remote_path, local.stat().st_size if local.exists() else 0, time.time()), str(local))
    meta = {**platform, "source_id": source_id, "binary_name": binary_name, "path": str(local), "size_bytes": local.stat().st_size, "created_at": time.time()}
    (directory / f"{binary_name}.meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def _stats(path: Path) -> tuple[int, int]:
    files = [item for item in path.rglob("*") if item.is_file()]
    return len(files), sum(item.stat().st_size for item in files)


def _safe_extract(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as handle:
            for member in handle.infolist():
                target = (destination / member.filename).resolve()
                if destination.resolve() not in target.parents and target != destination.resolve():
                    raise ValueError("压缩包包含非法路径")
            handle.extractall(destination)
        return
    suffix = archive.suffix.lower()
    if suffix in {".tar", ".gz", ".tgz", ".bz2", ".tbz2", ".xz", ".txz"}:
        try:
            with tarfile.open(archive) as handle:
                for member in handle.getmembers():
                    target = (destination / member.name).resolve()
                    if destination.resolve() not in target.parents and target != destination.resolve():
                        raise ValueError("压缩包包含非法路径")
                    if member.issym() or member.islnk():
                        raise ValueError("压缩包包含不支持的链接")
                handle.extractall(destination)
        except tarfile.TarError as exc:
            raise ValueError("不支持的压缩包格式") from exc
        return
    if suffix == ".7z":
        try:
            import py7zr
        except ImportError as exc:
            raise ValueError("缺少 py7zr，无法解压 .7z 文件") from exc
        with py7zr.SevenZipFile(archive, "r") as handle:
            handle.extractall(destination)
        return
    if suffix in {".rar", ".cab"}:
        extractor = shutil.which("7za") or shutil.which("7z") or shutil.which("unrar")
        if not extractor:
            raise ValueError("未找到 7z/7za/unrar，无法解压 RAR/CAB 文件")
        subprocess.run([extractor, "x", "-y", f"-o{destination}", str(archive)], check=True, capture_output=True, text=True, timeout=900)
        return
    raise ValueError("不支持的压缩包格式")


def _is_archive(filename: str) -> bool:
    return Path(filename).suffix.lower() in {".zip", ".tar", ".gz", ".tgz", ".bz2", ".tbz2", ".xz", ".txz", ".7z", ".rar", ".cab"}


def _flatten_single_root(directory: Path) -> None:
    entries = list(directory.iterdir())
    if len(entries) == 1 and entries[0].is_dir():
        child = entries[0]
        for item in child.iterdir():
            item.replace(directory / item.name)
        child.rmdir()


def _file_architecture(path: Path) -> str:
    with path.open("rb") as handle:
        header = handle.read(64)
    if header.startswith(b"\x7fELF") and len(header) >= 20:
        endian = "little" if header[5] == 1 else "big"
        machine = int.from_bytes(header[18:20], endian)
        return {0x3E: "x86_64", 0xB7: "AArch64", 0x28: "ARM32", 0x183: "AArch64"}.get(machine, "ELF")
    if header.startswith(b"MZ") and len(header) >= 64:
        offset = int.from_bytes(header[0x3C:0x40], "little")
        with path.open("rb") as handle:
            handle.seek(offset)
            machine = int.from_bytes(handle.read(2), "little")
        return {0x8664: "x86_64", 0xAA64: "AArch64", 0x14C: "x86", 0x1C0: "ARM32"}.get(machine, "PE")
    if len(header) >= 8:
        machine = int.from_bytes(header[4:8], "little")
        return {0x01000007: "x86_64", 0x0100000C: "AArch64", 0x00000007: "x86", 0x0000000C: "ARM32"}.get(machine, "")
    return ""


def _detect_artifact(directory: Path) -> tuple[str, list[str]]:
    binary_suffixes = {".so", ".dll", ".dylib", ".exe", ".bin", ".o", ".a", ".class", ".pyc"}
    architectures: set[str] = set()
    for path in directory.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() in binary_suffixes:
            architectures.add(_file_architecture(path) or path.suffix.lower().lstrip("."))
            continue
        with path.open("rb") as handle:
            header = handle.read(8)
        if header.startswith((b"\x7fELF", b"MZ", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe")):
            architectures.add(_file_architecture(path) or "Binary")
    if architectures:
        return "binary", sorted(architectures)
    return "source", []


def _detect_artifact_type(directory: Path) -> str:
    return _detect_artifact(directory)[0]


def import_source(name: str, source_type: str, location: str, kinds: list[str] | None = None) -> dict[str, Any]:
    name = name.strip()
    location = location.strip()
    if not name or not location:
        raise ValueError("源代码名称和来源不能为空")
    if source_type not in ("files", "folder", "archive", "url", "git"):
        raise ValueError("测试工具来源类型必须是 files、folder、archive、url 或 git")
    selected_kinds = normalize_kinds(kinds or [], name)
    if not selected_kinds:
        selected_kinds = infer_source_kinds(name)
    source_id = uuid.uuid4().hex[:12]
    directory = _ROOT / source_id
    directory.mkdir(parents=True, exist_ok=True)
    source_dir = directory / "source"
    try:
        if source_type == "folder":
            source = Path(location)
            if not source.is_dir():
                raise ValueError("本地源代码文件夹不存在")
            shutil.copytree(source, source_dir, dirs_exist_ok=True)
        elif source_type == "archive":
            archive = Path(location)
            if not archive.is_file():
                raise ValueError("本地源代码压缩包不存在")
            _safe_extract(archive, source_dir)
        elif source_type == "git":
            subprocess.run(["git", "clone", "--depth", "1", location, str(source_dir)], check=True, capture_output=True, text=True, timeout=900)
        else:
            parsed = urlparse(location)
            if parsed.scheme not in ("http", "https"):
                raise ValueError("网络 URL 必须使用 http 或 https")
            archive = directory / "archive.download"
            with requests.get(location, stream=True, timeout=60) as response:
                response.raise_for_status()
                with archive.open("wb") as handle:
                    for chunk in response.iter_content(1024 * 1024):
                        if chunk:
                            handle.write(chunk)
            _safe_extract(archive, source_dir)
            archive.unlink(missing_ok=True)
        file_count, size_bytes = _stats(source_dir)
        item = {
            "id": source_id, "name": name, "type": source_type,
            "location": location if source_type in ("git", "url") else "", "path": str(source_dir),
            "artifact_type": "archive" if source_type == "archive" else "source",
            "file_count": file_count, "size_bytes": size_bytes,
            "kinds": selected_kinds,
            **{key: value for key, value in infer_source_profile(name).items() if key != "kinds"},
            "created_at": time.time(),
        }
        with _LOCK:
            items = _load()
            items.append(item)
            _save(items)
        return _public(item)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise


def import_uploaded_source(name: str, source_type: str, files: list[dict[str, Any]], kinds: list[str] | None = None) -> dict[str, Any]:
    name = name.strip()
    if not name:
        raise ValueError("工具名称不能为空")
    if source_type not in ("files", "folder", "archive"):
        raise ValueError("上传类型必须是 files、folder 或 archive")
    if not files:
        raise ValueError("请选择要上传的文件")
    source_id = uuid.uuid4().hex[:12]
    directory = _UPLOAD_ROOT / source_id
    directory.mkdir(parents=True, exist_ok=True)
    source_dir = directory / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    try:
        if source_type == "archive":
            archive = directory / Path(files[0].get("filename") or "archive").name
            with archive.open("wb") as handle:
                shutil.copyfileobj(files[0]["file"], handle)
            _safe_extract(archive, source_dir)
            archive.unlink(missing_ok=True)
            _flatten_single_root(source_dir)
            artifact_type, architectures = _detect_artifact(source_dir)
        else:
            artifact_type = "source"
            for uploaded in files:
                relative = Path(uploaded.get("relative_path") or uploaded.get("filename") or "file")
                if relative.is_absolute() or ".." in relative.parts:
                    raise ValueError("上传文件包含非法路径")
                target = (source_dir / relative).resolve()
                if source_dir.resolve() not in target.parents and target != source_dir.resolve():
                    raise ValueError("上传文件包含非法路径")
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("wb") as handle:
                    shutil.copyfileobj(uploaded["file"], handle)
                if source_type == "files" and _is_archive(target.name):
                    extract_dir = source_dir / f"{target.stem}_extracted"
                    _safe_extract(target, extract_dir)
                    target.unlink(missing_ok=True)
            _flatten_single_root(source_dir)
            artifact_type, architectures = _detect_artifact(source_dir)
        file_count, size_bytes = _stats(source_dir)
        item = {
            "id": source_id, "name": name, "type": source_type, "location": "",
            "storage_root": str(_UPLOAD_ROOT),
            "path": str(source_dir), "artifact_type": artifact_type,
            "architectures": architectures,
            "file_count": file_count, "size_bytes": size_bytes,
            "kinds": normalize_kinds(kinds or [], name),
            **{key: value for key, value in infer_source_profile(name).items() if key != "kinds"},
            "created_at": time.time(),
        }
        with _LOCK:
            items = _load()
            items.append(item)
            _save(items)
        return _public(item)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise


def validate_url(url: str) -> dict[str, Any]:
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("请输入完整的 HTTP/HTTPS URL")
    try:
        response = requests.head(url, allow_redirects=True, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        if response.status_code >= 400:
            raise ValueError(f"URL 校验失败：HTTP {response.status_code}")
        filename = response.headers.get("Content-Disposition", "")
        match = re.search(r"filename\*?=([^;]+)", filename)
        filename = match.group(1).strip().strip('"') if match else Path(parsed.path).name
        return {"available": True, "filename": filename or "download.bin", "size_bytes": int(response.headers.get("Content-Length") or 0)}
    except requests.RequestException as exc:
        raise ValueError(f"URL 无法访问：{exc}") from exc


def import_url_source(name: str, url: str, kinds: list[str] | None = None, filename: str = "") -> dict[str, Any]:
    validated = {"filename": filename} if filename else validate_url(url)
    source_id = uuid.uuid4().hex[:12]
    directory = _UPLOAD_ROOT / source_id
    directory.mkdir(parents=True, exist_ok=True)
    item = {
        "id": source_id, "name": name.strip(), "type": "url", "location": url.strip(),
        "storage_root": str(_UPLOAD_ROOT), "path": "", "artifact_type": "source",
        "architectures": [], "file_count": 0, "size_bytes": 0,
        "kinds": normalize_kinds(kinds or [], name), "filename": validated["filename"],
        "status": "pending", "progress": 0, "error": "", "created_at": time.time(),
        **{key: value for key, value in infer_source_profile(name).items() if key != "kinds"},
    }
    with _LOCK:
        items = _load()
        items.append(item)
        _save(items)
    threading.Thread(target=_download_url_source, args=(source_id,), daemon=True).start()
    return _public(item)


def _update_url_source(source_id: str, **values: Any) -> None:
    with _LOCK:
        items = _load()
        item = next((entry for entry in items if entry.get("id") == source_id), None)
        if not item:
            return
        item.update(values)
        _save(items)


def _download_url_source(source_id: str) -> None:
    item = get_source(source_id)
    if not item:
        return
    url = item["location"]
    directory = Path(item.get("storage_root") or _UPLOAD_ROOT) / source_id
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / (item.get("filename") or Path(urlparse(url).path).name or "download.bin")
    temporary = archive.with_suffix(archive.suffix + ".part")
    source_dir = directory / "source"
    pause_event = threading.Event()
    _DOWNLOAD_EVENTS[source_id] = pause_event
    try:
        offset = temporary.stat().st_size if temporary.exists() else 0
        headers = {"User-Agent": "Mozilla/5.0"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        _update_url_source(source_id, status="downloading", error="")
        with requests.get(url, stream=True, timeout=(20, 120), headers=headers) as response:
            response.raise_for_status()
            if offset and response.status_code != 206:
                offset = 0
            content_range = response.headers.get("Content-Range", "")
            total = int(content_range.split("/")[-1]) if content_range else int(response.headers.get("Content-Length") or 0)
            downloaded = offset
            mode = "ab" if offset else "wb"
            with temporary.open(mode) as handle:
                for chunk in response.iter_content(1024 * 1024):
                    if not chunk:
                        continue
                    if pause_event.is_set():
                        _update_url_source(source_id, status="paused", downloaded_bytes=downloaded, progress=int(downloaded * 100 / total) if total else 0)
                        return
                    handle.write(chunk)
                    downloaded += len(chunk)
                    _update_url_source(source_id, downloaded_bytes=downloaded, total_bytes=total, progress=int(downloaded * 100 / total) if total else 0)
        temporary.replace(archive)
        source_dir.mkdir(parents=True, exist_ok=True)
        if _is_archive(archive.name):
            _safe_extract(archive, source_dir)
            archive.unlink(missing_ok=True)
        else:
            archive.replace(source_dir / archive.name)
        _flatten_single_root(source_dir)
        artifact_type, architectures = _detect_artifact(source_dir)
        file_count, size_bytes = _stats(source_dir)
        _update_url_source(source_id, status="success", progress=100, path=str(source_dir), artifact_type=artifact_type, architectures=architectures, file_count=file_count, size_bytes=size_bytes, error="")
    except Exception as exc:
        _update_url_source(source_id, status="error", error=str(exc))


def pause_url_download(source_id: str) -> dict[str, Any]:
    item = get_source(source_id)
    if not item or item.get("type") != "url" or item.get("status") != "downloading":
        raise ValueError("当前任务不在下载中")
    _DOWNLOAD_EVENTS[source_id].set()
    _update_url_source(source_id, status="pausing")
    return _public(get_source(source_id) or item)


def resume_url_download(source_id: str) -> dict[str, Any]:
    item = get_source(source_id)
    if not item or item.get("type") != "url" or item.get("status") not in ("paused", "pausing", "error", "pending"):
        raise ValueError("当前任务不支持继续下载")
    _update_url_source(source_id, status="downloading", error="")
    threading.Thread(target=_download_url_source, args=(source_id,), daemon=True).start()
    return _public(get_source(source_id) or item)


def delete_source(source_id: str) -> bool:
    with _LOCK:
        event = _DOWNLOAD_EVENTS.get(source_id)
        if event:
            event.set()
        items = _load()
        remaining = [item for item in items if item.get("id") != source_id]
        if len(remaining) == len(items):
            return False
        _save(remaining)
        item = next((entry for entry in items if entry.get("id") == source_id), {})
        shutil.rmtree(Path(item.get("storage_root") or _ROOT) / source_id, ignore_errors=True)
        shutil.rmtree(_ROOT / "precompiled" / source_id, ignore_errors=True)
        return True


def update_source_types(source_id: str, kinds: list[str]) -> dict[str, Any]:
    selected = normalize_kinds(kinds)
    with _LOCK:
        items = _load()
        item = next((entry for entry in items if entry.get("id") == source_id), None)
        if not item:
            raise KeyError("源代码不存在")
        item["kinds"] = selected
        _save(items)
        return _public(item)
