"""装机默认参数与操作系统标识解析。"""

from __future__ import annotations

import json
from typing import Any

from . import credentials, storage

SET_PREFIX = "provision."

_DEFAULTS: dict[str, Any] = {
    "username": "",
    "timezone": "Asia/Shanghai",
    "dns": "",
    "partition_method": "automatic",
    "partition_plan": {},
    "extra_params": {},
    "install_timeout_minutes": 45,
}


def defaults() -> dict[str, Any]:
    out: dict[str, Any] = {"admin_password": credentials.resolve_os_password()}
    for key, default in _DEFAULTS.items():
        raw = storage.get_setting(SET_PREFIX + key, "")
        if raw == "" or raw is None:
            out[key] = default
        elif isinstance(default, dict):
            try:
                out[key] = json.loads(raw)
            except (ValueError, TypeError):
                out[key] = default
        elif isinstance(default, int):
            try:
                out[key] = int(raw)
            except ValueError:
                out[key] = default
        else:
            out[key] = raw
    return out


def public_defaults() -> dict[str, Any]:
    out = {key: value for key, value in defaults().items() if key != "admin_password"}
    out["has_admin_password"] = bool(defaults().get("admin_password"))
    return out


def save_defaults(data: dict[str, Any]) -> dict[str, Any]:
    for key in _DEFAULTS:
        if key not in data or data[key] is None:
            continue
        value = data[key]
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        storage.set_setting(SET_PREFIX + key, str(value))
    if data.get("admin_password"):
        credentials.save_os_password(str(data["admin_password"]))
    return public_defaults()


def resolve_os_id(value: Any) -> str:
    from .catalog.os_images import OS_CATALOG, get_os

    text = str(value or "").strip()
    if not text:
        return ""
    if get_os(text):
        return text
    if text.isdigit():
        rec = storage.get_pxe_iso(int(text))
        if rec:
            family = str(rec.get("os_family") or "").lower()
            version = str(rec.get("version") or rec.get("os_variant") or "").lower()
            for entry in OS_CATALOG:
                entry_id = entry.get("id", "")
                if entry_id.startswith(family) and (not version or version.split(".")[0] in entry_id):
                    return entry_id
            for entry in OS_CATALOG:
                if entry.get("id", "").startswith(family):
                    return entry["id"]
    low = text.lower()
    candidates = [
        entry for entry in OS_CATALOG
        if entry.get("family") == low or entry.get("id", "").startswith(low)
    ]
    return candidates[-1]["id"] if candidates else ""
