"""压力测试工具源代码导入与管理。"""

from __future__ import annotations

import json
import os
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
_ROOT = config.DATA_DIR / "stress_sources"
_LOCK = threading.RLock()


def infer_source_kinds(name: str) -> list[str]:
    lowered = (name or "").lower()
    if "stress-ng" in lowered:
        return ["x86cpu", "armcpu", "memory", "disk"]
    if "gpu-burn" in lowered or "gpu_burn" in lowered:
        return ["gpu"]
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
            "kinds": ["gpu"],
            "system_types": ["linux"],
            "dependencies": "gcc, g++, make, CUDA Toolkit (nvcc)",
            "build_command": "make -j$(nproc) -C {source} && cp {source}/gpu_burn {tool}",
            "kind_commands": {"gpu": "{tool} -d {duration}"},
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
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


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
        "location": item.get("location") or "",
        "file_count": int(item.get("file_count") or 0),
        "size_bytes": int(item.get("size_bytes") or 0),
        "kinds": item.get("kinds") or profile["kinds"],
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
    with tarfile.open(archive) as handle:
        for member in handle.getmembers():
            target = (destination / member.name).resolve()
            if destination.resolve() not in target.parents and target != destination.resolve():
                raise ValueError("压缩包包含非法路径")
            if member.issym() or member.islnk():
                raise ValueError("压缩包包含不支持的链接")
        handle.extractall(destination)


def import_source(name: str, source_type: str, location: str, kinds: list[str] | None = None) -> dict[str, Any]:
    name = name.strip()
    location = location.strip()
    if not name or not location:
        raise ValueError("源代码名称和来源不能为空")
    if source_type not in ("local", "archive", "url", "git"):
        raise ValueError("源代码来源类型必须是 local、archive、url 或 git")
    valid_kinds = {"x86cpu", "armcpu", "memory", "disk", "gpu"}
    selected_kinds = [kind for kind in (kinds or []) if kind in valid_kinds]
    if not selected_kinds:
        selected_kinds = infer_source_kinds(name)
    source_id = uuid.uuid4().hex[:12]
    directory = _ROOT / source_id
    directory.mkdir(parents=True, exist_ok=True)
    source_dir = directory / "source"
    try:
        if source_type == "local":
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
            "location": location, "path": str(source_dir),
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


def delete_source(source_id: str) -> bool:
    with _LOCK:
        items = _load()
        remaining = [item for item in items if item.get("id") != source_id]
        if len(remaining) == len(items):
            return False
        _save(remaining)
        shutil.rmtree(_ROOT / source_id, ignore_errors=True)
        shutil.rmtree(_ROOT / "precompiled" / source_id, ignore_errors=True)
        return True


def update_source_types(source_id: str, kinds: list[str]) -> dict[str, Any]:
    valid_kinds = {"x86cpu", "armcpu", "memory", "disk", "gpu"}
    selected = [kind for kind in kinds if kind in valid_kinds]
    with _LOCK:
        items = _load()
        item = next((entry for entry in items if entry.get("id") == source_id), None)
        if not item:
            raise KeyError("源代码不存在")
        item["kinds"] = selected
        _save(items)
        return _public(item)
