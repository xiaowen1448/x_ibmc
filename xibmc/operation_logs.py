"""全局操作审计日志。"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from . import storage

_KEY = "operation.logs"
_LOCK = threading.RLock()


def record(method: str, path: str, status: int, duration_ms: float, message: str = "") -> None:
    item = {
        "id": f"{int(time.time() * 1000)}-{threading.get_ident()}",
        "timestamp": time.time(),
        "method": method,
        "path": path,
        "status": status,
        "duration_ms": round(duration_ms, 2),
        "message": message or ("成功" if 200 <= status < 400 else "失败"),
    }
    with _LOCK:
        try:
            items = json.loads(storage.get_setting(_KEY, "[]"))
        except (TypeError, ValueError):
            items = []
        if not isinstance(items, list):
            items = []
        items.insert(0, item)
        del items[2000:]
        storage.set_setting(_KEY, json.dumps(items, ensure_ascii=False))


def list_logs(limit: int = 200) -> list[dict[str, Any]]:
    with _LOCK:
        try:
            items = json.loads(storage.get_setting(_KEY, "[]"))
        except (TypeError, ValueError):
            return []
    return items[: max(1, min(int(limit), 2000))] if isinstance(items, list) else []
