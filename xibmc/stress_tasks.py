"""压力测试任务模板持久化。"""

from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any

from . import storage

_KEY = "stress.tasks"
_LOCK = threading.RLock()
_FIELDS = (
    "name", "mode", "host_id", "kinds", "duration_min", "percent", "workers",
    "cpu_method", "mem_mb", "gpu_index", "tool", "exe_path",
)


def _load() -> list[dict[str, Any]]:
    try:
        items = json.loads(storage.get_setting(_KEY, "[]"))
    except (TypeError, ValueError):
        return []
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _save(items: list[dict[str, Any]]) -> None:
    storage.set_setting(_KEY, json.dumps(items, ensure_ascii=False))


def list_tasks() -> list[dict[str, Any]]:
    with _LOCK:
        return list(reversed(_load()))


def get_task(task_id: str) -> dict[str, Any] | None:
    with _LOCK:
        return next((dict(item) for item in _load() if item.get("id") == task_id), None)


def save_task(payload: dict[str, Any], task_id: str = "") -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("任务名称不能为空")
    kinds = payload.get("kinds") or []
    if isinstance(kinds, str):
        kinds = [kinds]
    kinds = [kind for kind in kinds if kind in ("cpu", "memory", "gpu", "nvidia_gpu", "ascend_gpu")]
    if not kinds:
        raise ValueError("请至少选择一种测试类型")
    with _LOCK:
        items = _load()
        item = next((entry for entry in items if entry.get("id") == task_id), None)
        now = time.time()
        if item is None:
            item = {"id": uuid.uuid4().hex[:12], "created_at": now, "last_status": "未运行"}
            items.append(item)
        for key in _FIELDS:
            if key in payload:
                item[key] = payload[key]
        item["name"] = name
        item["kinds"] = kinds
        item["updated_at"] = now
        _save(items)
        return dict(item)


def delete_task(task_id: str) -> bool:
    with _LOCK:
        items = _load()
        remaining = [item for item in items if item.get("id") != task_id]
        if len(remaining) == len(items):
            return False
        _save(remaining)
        return True


def update_run(task_id: str, run_id: str, status: str) -> None:
    with _LOCK:
        items = _load()
        for item in items:
            if item.get("id") == task_id:
                item["last_run_id"] = run_id
                item["last_status"] = status
                item["updated_at"] = time.time()
                _save(items)
                return
