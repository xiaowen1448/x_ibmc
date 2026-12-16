"""平台用户管理：用户资料、角色、状态与加密凭据。"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from typing import Any

from . import crypto, operation_logs, storage
from .passhash import hash_password

_KEY = "platform.users"
_LOCK = threading.RLock()
_ROLES = {"admin", "operator", "viewer"}
_STATUSES = {"enabled", "disabled"}


def _load() -> list[dict[str, Any]]:
    try:
        items = json.loads(storage.get_setting(_KEY, "[]"))
    except (TypeError, ValueError):
        return []
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _save(items: list[dict[str, Any]]) -> None:
    storage.set_setting(_KEY, json.dumps(items, ensure_ascii=False))


def _public(item: dict[str, Any]) -> dict[str, Any]:
    result = {key: value for key, value in item.items() if key not in {"password_enc", "password_hash", "password_salt"}}
    result["has_password"] = bool(item.get("password_enc"))
    return result


def _validate(payload: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
    username = str(payload.get("username") or (current or {}).get("username") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", username):
        raise ValueError("用户名需为 3-32 位字母、数字、点、下划线或短横线")
    role = str(payload.get("role") or (current or {}).get("role") or "viewer")
    if role not in _ROLES:
        raise ValueError("无效的用户角色")
    status = str(payload.get("status") or (current or {}).get("status") or "enabled")
    if status not in _STATUSES:
        raise ValueError("无效的用户状态")
    password = str(payload.get("password") or "")
    if not current and len(password) < 6:
        raise ValueError("新建用户密码至少 6 位")
    if current and password and len(password) < 6:
        raise ValueError("密码至少 6 位")
    return {
        "username": username,
        "real_name": str(payload.get("real_name") or (current or {}).get("real_name") or "").strip(),
        "email": str(payload.get("email") or (current or {}).get("email") or "").strip(),
        "phone": str(payload.get("phone") or (current or {}).get("phone") or "").strip(),
        "role": role,
        "status": status,
        "password": password,
    }


def list_users() -> list[dict[str, Any]]:
    with _LOCK:
        return [_public(item) for item in sorted(_load(), key=lambda item: item.get("created_at", 0), reverse=True)]


def create_user(payload: dict[str, Any]) -> dict[str, Any]:
    data = _validate(payload)
    with _LOCK:
        items = _load()
        if any(item.get("username") == data["username"] for item in items):
            raise ValueError("用户名已存在")
        now = time.time()
        password = data["password"]
        salt = uuid.uuid4().hex
        item = {
            "id": uuid.uuid4().hex[:12],
            "username": data["username"],
            "real_name": data["real_name"],
            "email": data["email"],
            "phone": data["phone"],
            "role": data["role"],
            "status": data["status"],
            "password_enc": crypto.encrypt(password),
            "password_hash": hash_password(password),
            "password_salt": salt,
            "created_at": now,
            "updated_at": now,
            "last_login_at": 0,
        }
        items.insert(0, item)
        _save(items)
        operation_logs.record("USER_CREATE", f"user:{item['id']}", 200, 0, f"新建用户 {item['username']}")
        return _public(item)


def update_user(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        items = _load()
        item = next((entry for entry in items if entry.get("id") == user_id), None)
        if not item:
            raise ValueError("用户不存在")
        data = _validate(payload, item)
        if any(entry.get("id") != user_id and entry.get("username") == data["username"] for entry in items):
            raise ValueError("用户名已存在")
        item.update({key: value for key, value in data.items() if key != "password"})
        if data["password"]:
            item["password_enc"] = crypto.encrypt(data["password"])
            item["password_hash"] = hash_password(data["password"])
            item["password_salt"] = uuid.uuid4().hex
        item["updated_at"] = time.time()
        _save(items)
        operation_logs.record("USER_UPDATE", f"user:{user_id}", 200, 0, f"更新用户 {item['username']}")
        return _public(item)


def delete_user(user_id: str) -> bool:
    with _LOCK:
        items = _load()
        item = next((entry for entry in items if entry.get("id") == user_id), None)
        if not item:
            return False
        _save([entry for entry in items if entry.get("id") != user_id])
        operation_logs.record("USER_DELETE", f"user:{user_id}", 200, 0, f"删除用户 {item.get('username')}")
        return True


def reset_password(user_id: str, password: str) -> dict[str, Any]:
    if len(str(password or "")) < 6:
        raise ValueError("密码至少 6 位")
    return update_user(user_id, {"password": password})


def reveal_password(user_id: str) -> str:
    with _LOCK:
        item = next((entry for entry in _load() if entry.get("id") == user_id), None)
        if not item:
            raise ValueError("用户不存在")
        password = crypto.decrypt(item.get("password_enc") or "")
        operation_logs.record("USER_PASSWORD_VIEW", f"user:{user_id}", 200, 0, f"查看用户 {item.get('username')} 的密码")
        return password
