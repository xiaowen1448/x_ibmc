"""压力测试主机档案：加密保存 SSH/WinRM 凭据并维护连接状态。"""

from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any

from . import crypto, storage

_KEY = "stress.hosts"
_LOCK = threading.RLock()
_STATUS: dict[str, dict[str, Any]] = {}
_TASK_FIELDS = {
    "kinds": ["x86cpu", "memory", "gpu"],
    "duration_min": 10,
    "percent": 99,
    "workers": 0,
    "cpu_method": "all",
    "mem_mb": 0,
    "gpu_index": 0,
    "tool": "auto",
    "exe_path": "",
    "parameter_id": "",
    "gpu_install_enabled": False,
    "gpu_profile_id": "nvidia-570-cuda128",
    "disk_options": {},
    "result_template_id": "",
}


def _load() -> list[dict[str, Any]]:
    try:
        items = json.loads(storage.get_setting(_KEY, "[]"))
    except (TypeError, ValueError):
        return []
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _save(items: list[dict[str, Any]]) -> None:
    storage.set_setting(_KEY, json.dumps(items, ensure_ascii=False))


def _public(item: dict[str, Any]) -> dict[str, Any]:
    status = _STATUS.get(item["id"], {})
    return {
        "id": item["id"],
        "name": item.get("name") or item.get("host") or "",
        "host": item.get("host") or "",
        "port": int(item.get("port") or 0),
        "username": item.get("username") or "",
        "os": item.get("os") or "linux",
        "system_type": item.get("system_type") or ("windows" if item.get("os") == "windows" else "linux"),
        "distro": item.get("distro") or "generic",
        "detected_distro": item.get("detected_distro") or "",
        "detected_system": item.get("detected_system") or "",
        "os_version": item.get("os_version") or "",
        "arch": item.get("arch") or "",
        "transport": item.get("transport") or "ssh",
        "note": item.get("note") or "",
        "gpu_install_enabled": bool(item.get("gpu_install_enabled")),
        "gpu_profile_id": item.get("gpu_profile_id") or "nvidia-570-cuda128",
        "created_at": item.get("created_at") or 0,
        "last_login_at": status.get("last_login_at") or item.get("last_login_at") or 0,
        "connection_status": status.get("connection_status", item.get("connection_status", "not_logged_in")),
        "message": status.get("message", item.get("message", "")),
        "tools": item.get("tools", {}),
        "task_status": status.get("task_status", item.get("task_status", "已就绪")),
        "active_run_id": status.get("active_run_id", item.get("active_run_id", "")),
        "last_run_id": status.get("last_run_id", item.get("last_run_id", "")),
        **{key: item.get(key, default) for key, default in _TASK_FIELDS.items()},
    }


def list_hosts() -> list[dict[str, Any]]:
    with _LOCK:
        return [_public(item) for item in _load()]


def get_host(host_id: str) -> dict[str, Any] | None:
    with _LOCK:
        item = next((entry for entry in _load() if entry.get("id") == host_id), None)
        if not item:
            return None
        result = dict(item)
        result["password"] = crypto.decrypt(item.get("password_enc") or "")
        return result


def host_endpoint(payload: dict[str, Any]) -> tuple[str, int, str, str]:
    transport = str(payload.get("transport") or "ssh")
    return (
        str(payload.get("host") or "").strip(),
        int(payload.get("port") or (5985 if transport == "winrm" else 22)),
        str(payload.get("username") or "").strip(),
        transport,
    )


def find_host(payload: dict[str, Any]) -> dict[str, Any] | None:
    endpoint = host_endpoint(payload)
    with _LOCK:
        return next((_public(item) for item in _load() if host_endpoint(item) == endpoint), None)


def save_host(payload: dict[str, Any], host_id: str = "", *, preserve_status: bool = False, reuse_endpoint: bool = False) -> dict[str, Any]:
    host = str(payload.get("host") or "").strip()
    username = str(payload.get("username") or "").strip()
    if not host:
        raise ValueError("IP 地址 / 主机名不能为空")
    if not username:
        raise ValueError("用户名不能为空")
    transport = str(payload.get("transport") or "ssh")
    if transport not in ("ssh", "winrm"):
        raise ValueError("连接类型必须是 SSH 或 WinRM")
    with _LOCK:
        items = _load()
        item = next((entry for entry in items if entry.get("id") == host_id), None)
        if item is None and reuse_endpoint:
            endpoint = host_endpoint(payload)
            item = next((entry for entry in items if host_endpoint(entry) == endpoint), None)
            if item is not None:
                host_id = item["id"]
        now = time.time()
        if item is None:
            item = {"id": uuid.uuid4().hex[:12], "created_at": now, "task_status": "已就绪"}
            items.append(item)
        item.update({
            "name": str(payload.get("name") or host).strip(),
            "host": host,
            "port": int(payload.get("port") or (22 if transport == "ssh" else 5985)),
            "username": username,
            "os": "windows" if transport == "winrm" else str(payload.get("os") or "linux"),
            "system_type": str(payload.get("system_type") or ("windows" if transport == "winrm" else "linux")),
            "distro": str(payload.get("distro") or "generic").lower(),
            "detected_distro": str(payload.get("detected_distro") or item.get("detected_distro") or ""),
            "detected_system": str(payload.get("detected_system") or item.get("detected_system") or ""),
            "os_version": str(payload.get("os_version") or item.get("os_version") or ""),
            "arch": str(payload.get("arch") or item.get("arch") or ""),
            "transport": transport,
            "note": str(payload.get("note") or "").strip(),
            "updated_at": now,
            **{key: payload.get(key, item.get(key, default)) for key, default in _TASK_FIELDS.items()},
        })
        password = payload.get("password")
        if password is not None:
            item["password_enc"] = crypto.encrypt(str(password))
        _save(items)
        current = dict(_STATUS.get(item["id"], {}))
        if not preserve_status:
            current.update({"connection_status": "not_logged_in", "message": "档案已保存，尚未登录"})
            _STATUS[item["id"]] = current
        return _public(item)


def delete_host(host_id: str) -> bool:
    with _LOCK:
        items = _load()
        remaining = [item for item in items if item.get("id") != host_id]
        if len(remaining) == len(items):
            return False
        _save(remaining)
        _STATUS.pop(host_id, None)
        return True


def update_status(host_id: str, status: str, message: str = "", tools: dict[str, Any] | None = None) -> None:
    with _LOCK:
        items = _load()
        if not any(entry.get("id") == host_id for entry in items):
            return
        current = _STATUS.get(host_id, {})
        current["connection_status"] = status
        current["message"] = message
        if tools is not None:
            current["tools"] = tools
        if status == "connected":
            current["last_login_at"] = time.time()
        for item in items:
            if item.get("id") == host_id:
                item["connection_status"] = status
                item["message"] = message
                if tools is not None:
                    item["tools"] = tools
                if current.get("last_login_at"):
                    item["last_login_at"] = current["last_login_at"]
        _save(items)
        _STATUS[host_id] = current


def update_task_status(host_id: str, status: str, run_id: str = "") -> None:
    with _LOCK:
        items = _load()
        if not any(entry.get("id") == host_id for entry in items):
            return
        current = _STATUS.setdefault(host_id, {})
        current["task_status"] = status
        current["active_run_id"] = run_id
        last_run_id = current.get("last_run_id", "")
        if run_id:
            current["last_run_id"] = run_id
            last_run_id = run_id
        for item in items:
            if item.get("id") == host_id:
                item["task_status"] = status
                item["active_run_id"] = run_id
                item["last_run_id"] = last_run_id
        _save(items)
