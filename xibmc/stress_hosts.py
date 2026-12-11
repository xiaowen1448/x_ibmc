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
        "transport": item.get("transport") or "ssh",
        "note": item.get("note") or "",
        "created_at": item.get("created_at") or 0,
        "last_login_at": status.get("last_login_at") or item.get("last_login_at") or 0,
        "connection_status": status.get("connection_status", "not_logged_in"),
        "message": status.get("message", ""),
        "tools": status.get("tools", {}),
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


def save_host(payload: dict[str, Any], host_id: str = "") -> dict[str, Any]:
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
        now = time.time()
        if item is None:
            item = {"id": uuid.uuid4().hex[:12], "created_at": now}
            items.append(item)
        item.update({
            "name": str(payload.get("name") or host).strip(),
            "host": host,
            "port": int(payload.get("port") or (22 if transport == "ssh" else 5985)),
            "username": username,
            "os": "windows" if transport == "winrm" else str(payload.get("os") or "linux"),
            "transport": transport,
            "note": str(payload.get("note") or "").strip(),
            "updated_at": now,
        })
        password = payload.get("password")
        if password is not None:
            item["password_enc"] = crypto.encrypt(str(password))
        _save(items)
        _STATUS[item["id"]] = {"connection_status": "not_logged_in", "message": "档案已保存，尚未登录"}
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
        item = next((entry for entry in _load() if entry.get("id") == host_id), None)
        if not item:
            return
        current = _STATUS.get(host_id, {})
        current["connection_status"] = status
        current["message"] = message
        if tools is not None:
            current["tools"] = tools
        if status == "connected":
            current["last_login_at"] = time.time()
            items = _load()
            saved = next((entry for entry in items if entry.get("id") == host_id), None)
            if saved:
                saved["last_login_at"] = current["last_login_at"]
                _save(items)
        _STATUS[host_id] = current
