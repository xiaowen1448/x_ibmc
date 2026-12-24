"""ISO 分片上传与断点续传状态管理。"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import storage

_TASK_KEY = "imagelib.upload_tasks"
_CHUNK_SIZE = 4 * 1024 * 1024
_LOCK = threading.RLock()


def _tasks() -> dict[str, dict[str, Any]]:
    try:
        value = json.loads(storage.get_setting(_TASK_KEY, "{}"))
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _save(tasks: dict[str, dict[str, Any]]) -> None:
    storage.set_setting(_TASK_KEY, json.dumps(tasks, ensure_ascii=False))


def _iso_dir() -> Path:
    from . import media
    directory = media.iso_dir().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _part_path(upload_id: str) -> Path:
    return _iso_dir() / f".xibmc-{upload_id}.part"


def create_upload(filename: str, size: int, iso_id: int = 0) -> dict[str, Any]:
    from .imaging.iso_catalog import ISOCatalog

    if Path(filename).name != filename or Path(filename).suffix.lower() not in (".iso", ".img"):
        raise ValueError("仅支持 .iso/.img 文件名")
    if int(size or 0) <= 0:
        raise ValueError("文件大小不能为 0")
    catalog = ISOCatalog()
    record = catalog.get(iso_id) if iso_id else catalog.get_by_filename(filename)
    if record is None:
        record = catalog.register_pending(filename, int(size))
    from . import imagelib
    storage.update_pxe_iso(record.id, {"status": "uploading", "error_msg": ""})
    imagelib.set_iso_metadata(record.id, {
        "storage_mode": "copy", "validation": "pending",
        "message": "等待上传", "source_path": "",
    })
    tasks = _tasks()
    for task in tasks.values():
        if task.get("iso_id") == record.id and task.get("status") in {"uploading", "paused"}:
            task["status"] = "uploading"
            task["filename"] = record.filename
            imagelib.set_iso_metadata(record.id, {
                "validation": "pending", "message": "正在上传",
            })
            _save(tasks)
            return _public(task)
    upload_id = uuid.uuid4().hex
    part = _part_path(upload_id)
    part.touch()
    task = {
        "id": upload_id, "iso_id": record.id, "filename": record.filename,
        "size": int(size), "offset": 0, "chunk_size": _CHUNK_SIZE,
        "status": "uploading", "error": "", "created_at": time.time(),
        "kind": "local-upload", "read_seconds": 0.0, "write_seconds": 0.0,
    }
    tasks[upload_id] = task
    _save(tasks)
    imagelib.set_iso_metadata(record.id, {
        "validation": "pending", "message": "正在上传",
    })
    return _public(task)


def _public(task: dict[str, Any]) -> dict[str, Any]:
    offset = int(task.get("offset") or 0)
    size = int(task.get("size") or 0)
    io_seconds = float(task.get("read_seconds") or 0) + float(task.get("write_seconds") or 0)
    if io_seconds <= 0 and offset > 0:
        io_seconds = max(0.001, time.time() - float(task.get("created_at") or time.time()))
    speed = int(offset / io_seconds) if io_seconds > 0 else 0
    return {
        **{key: value for key, value in task.items() if key != "part_path"},
        "kind": task.get("kind") or "local-upload",
        "percent": round(offset * 100 / max(size, 1), 2),
        "speed": speed,
        "eta_seconds": int((size - offset) / speed) if speed > 0 and size > offset else 0,
    }


def get_upload(upload_id: str) -> dict[str, Any]:
    task = _tasks().get(upload_id)
    if task is None:
        raise FileNotFoundError("上传任务不存在")
    return _public(task)


def append_chunk(upload_id: str, offset: int, data: bytes, read_seconds: float = 0.0) -> dict[str, Any]:
    with _LOCK:
        tasks = _tasks()
        task = tasks.get(upload_id)
        if task is None:
            raise FileNotFoundError("上传任务不存在")
        if task.get("status") != "uploading":
            raise ValueError("上传任务已暂停或结束")
        current = int(task.get("offset") or 0)
        if int(offset) != current:
            if 0 <= int(offset) < current and int(offset) + len(data) <= current:
                return _public(task)
            raise ValueError(f"上传偏移量不匹配，当前应为 {current}")
        if current + len(data) > int(task["size"]):
            raise ValueError("上传数据超过文件声明大小")
        part = _part_path(upload_id)
        write_started = time.perf_counter()
        with part.open("r+b") as handle:
            handle.seek(current)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        write_seconds = time.perf_counter() - write_started
        task["offset"] = current + len(data)
        task["read_seconds"] = float(task.get("read_seconds") or 0) + max(0.0, read_seconds)
        task["write_seconds"] = float(task.get("write_seconds") or 0) + write_seconds
        _save(tasks)
        return _public(task)


def pause_upload(upload_id: str) -> dict[str, Any]:
    with _LOCK:
        tasks = _tasks()
        task = tasks.get(upload_id)
        if task is None:
            raise FileNotFoundError("上传任务不存在")
        if task.get("status") != "uploading":
            raise ValueError("当前任务无法暂停")
        task["status"] = "paused"
        _save(tasks)
        return _public(task)


def resume_upload(upload_id: str) -> dict[str, Any]:
    with _LOCK:
        tasks = _tasks()
        task = tasks.get(upload_id)
        if task is None:
            raise FileNotFoundError("上传任务不存在")
        if task.get("status") != "paused":
            raise ValueError("当前任务无法继续")
        task["status"] = "uploading"
        _save(tasks)
        return _public(task)


def complete_upload(upload_id: str) -> dict[str, Any]:
    from .imaging.iso_catalog import ISOCatalog

    tasks = _tasks()
    task = tasks.get(upload_id)
    if task is None:
        raise FileNotFoundError("上传任务不存在")
    if task.get("status") == "done":
        return _public(task)
    part = _part_path(upload_id)
    if int(task.get("offset") or 0) != int(task["size"]) or part.stat().st_size != int(task["size"]):
        raise ValueError("文件尚未上传完成")
    directory = _iso_dir()
    target = directory / task["filename"]
    if target.exists():
        stem, suffix = target.stem, target.suffix
        counter = 1
        while target.exists():
            target = directory / f"{stem}_{counter}{suffix}"
            counter += 1
    os.replace(part, target)
    catalog = ISOCatalog()
    record = catalog.get(int(task["iso_id"]))
    if record is not None and record.filename != target.name:
        storage.update_pxe_iso(record.id, {"filename": target.name})
    task.update({
        "filename": target.name, "status": "done", "offset": int(task["size"]),
        "path": str(target), "finished_at": time.time(),
    })
    _save(tasks)
    record = catalog.register_iso(target.name, source="upload")
    task["iso_id"] = record.id
    _save(tasks)
    return {**_public(task), "item": record.to_dict()}


def cancel_upload(upload_id: str) -> dict[str, Any]:
    from .imaging.iso_catalog import ISOCatalog

    tasks = _tasks()
    task = tasks.get(upload_id)
    if task is None:
        raise FileNotFoundError("上传任务不存在")
    _part_path(upload_id).unlink(missing_ok=True)
    task.update({"status": "cancelled", "error": "已取消", "finished_at": time.time()})
    _save(tasks)
    catalog = ISOCatalog()
    record = catalog.get(int(task.get("iso_id") or 0))
    if record is not None and record.status == "uploading":
        catalog.delete_iso(record.id, cleanup_files=False)
    return _public(task)


def cleanup_uploads() -> None:
    for upload_id, task in _tasks().items():
        if task.get("status") == "uploading":
            continue
        _part_path(upload_id).unlink(missing_ok=True)
