from __future__ import annotations

import json
import threading
import uuid
from typing import Any

from . import storage

_KEY = "stress.gpu.domestic_profiles"
_OVERRIDES_KEY = "stress.gpu.domestic_profile_overrides"
_DELETED_KEY = "stress.gpu.domestic_profiles_deleted"
_LOCK = threading.RLock()
COMPATIBILITY_URL = "https://www.hiascend.com/hardware/compatibility"
DOWNLOAD_URL = "https://www.hiascend.com/hardware/firmware-drivers"

_DEFAULTS = [
    {
        "id": "ascend-910b-cann8rc3-kylin-arm",
        "name": "Ascend 910B + CANN 8.0.RC3（麒麟 aarch64）",
        "gpu_models": ["Ascend 910B", "Ascend 910B1", "Ascend 910B2"],
        "systems": ["kylin-v10"], "arch": "aarch64",
        "driver_version": "24.1.rc3", "cann_version": "8.0.RC3",
    },
    {
        "id": "atlas-300i-a2-cann8rc3-openeuler-x86",
        "name": "Atlas 300I A2 + CANN 8.0.RC3（openEuler x86_64）",
        "gpu_models": ["Atlas 300I A2", "Atlas 300I Pro"],
        "systems": ["openeuler2203sp3", "openeuler2203sp4", "openeuler2403"], "arch": "x86_64",
        "driver_version": "24.1.rc3", "cann_version": "8.0.RC3",
    },
    {
        "id": "ascend-910b-cann7-ubuntu-x86",
        "name": "Ascend 910B + CANN 7.0（Ubuntu x86_64）",
        "gpu_models": ["Ascend 910B", "Ascend 910B1"],
        "systems": ["ubuntu2204", "ubuntu2404"], "arch": "x86_64",
        "driver_version": "23.0.0", "cann_version": "7.0.0",
    },
    {
        "id": "atlas-300t-pro-cann8-openeuler-arm",
        "name": "Atlas 300T Pro + CANN 8.0（openEuler aarch64）",
        "gpu_models": ["Atlas 300T Pro", "Atlas 300T"],
        "systems": ["openeuler2203sp3", "openeuler2203sp4", "openeuler2403"], "arch": "aarch64",
        "driver_version": "24.1.0", "cann_version": "8.0.0",
    },
    {
        "id": "ascend-910b-cann921-kylin-arm",
        "name": "Ascend 910B + CANN 9.2.1（麒麟 aarch64）",
        "gpu_models": ["Ascend 910B", "Ascend 910B1", "Ascend 910B2"],
        "systems": ["kylin-v10", "openeuler2203sp3", "openeuler2203sp4"], "arch": "aarch64",
        "driver_version": "26.2.RC1", "cann_version": "9.2.1",
        "driver_url": "https://ascend-repo.obs.cn-east-2.myhuaweicloud.com/Ascend%20HDK/Ascend%20HDK%2026.2.RC1/Ascend-hdk-910b-npu-driver_26.2.rc1_linux-aarch64.run",
        "cann_url": "https://ascend-repo.obs.cn-east-2.myhuaweicloud.com/CANN/Ascend-cann-toolkit_9.2.1_linux-aarch64.run",
    },
]


def _load() -> list[dict[str, Any]]:
    try:
        items = json.loads(storage.get_setting(_KEY, "[]"))
    except (TypeError, ValueError):
        items = []
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _save(items: list[dict[str, Any]]) -> None:
    storage.set_setting(_KEY, json.dumps(items, ensure_ascii=False))


def list_profiles() -> list[dict[str, Any]]:
    with _LOCK:
        deleted = set(json.loads(storage.get_setting(_DELETED_KEY, "[]")))
        overrides = json.loads(storage.get_setting(_OVERRIDES_KEY, "{}"))
        profiles = []
        for item in _DEFAULTS:
            if item["id"] in deleted:
                continue
            merged = {**item, **overrides.get(item["id"], {})}
            merged["vendor"] = "ascend"
            merged.update({"driver_url": merged.get("driver_url", DOWNLOAD_URL), "cann_url": merged.get("cann_url", DOWNLOAD_URL), "compatibility_url": COMPATIBILITY_URL, "verified": False})
            profiles.append(merged)
        profiles.extend({**item, "vendor": "ascend"} for item in _load())
        return profiles


def get_profile(profile_id: str) -> dict[str, Any]:
    profile = next((item for item in list_profiles() if item.get("id") == profile_id), None)
    if not profile:
        raise ValueError("国产 GPU 驱动配置不存在")
    return profile


def _validate(payload: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
    merged = {**(current or {}), **payload}
    profile = {key: str(merged.get(key) or "").strip() for key in ("name", "arch", "driver_version", "cann_version")}
    profile["vendor"] = "ascend"
    if not all(profile.values()):
        raise ValueError("请完整填写名称、架构、驱动版本和 CANN 版本")
    if profile["arch"] not in ("x86_64", "aarch64"):
        raise ValueError("架构仅支持 x86_64 / aarch64")
    profile.update({
        "id": str(merged.get("id") or "domestic-" + uuid.uuid4().hex[:10]),
        "gpu_models": [str(item).strip() for item in (merged.get("gpu_models") or []) if str(item).strip()],
        "systems": [str(item).strip() for item in (merged.get("systems") or []) if str(item).strip()],
        "driver_url": str(merged.get("driver_url") or DOWNLOAD_URL),
        "firmware_url": str(merged.get("firmware_url") or DOWNLOAD_URL),
        "cann_url": str(merged.get("cann_url") or DOWNLOAD_URL),
        "cann_ops_url": str(merged.get("cann_ops_url") or DOWNLOAD_URL),
        "firmware_text": str(merged.get("firmware_text") or ""),
        "cann_text": str(merged.get("cann_text") or ""),
        "toolkit_cann_version_id": str(merged.get("toolkit_cann_version_id") or ""),
        "toolkit_cann_version": str(merged.get("toolkit_cann_version") or ""),
        "firmware_cann_version_id": str(merged.get("firmware_cann_version_id") or merged.get("cann_version_id") or ""),
        "firmware_cann_version": str(merged.get("firmware_cann_version") or merged.get("cann_version") or ""),
        "ascend_user": str(merged.get("ascend_user") or "HwHiAiUser"),
        "ascend_group": str(merged.get("ascend_group") or "HwHiAiUser"),
        "compatibility_url": str(merged.get("compatibility_url") or COMPATIBILITY_URL),
        "reference": str(merged.get("reference") or "昇腾官方兼容性与驱动下载页面"),
        "verified": bool(merged.get("verified", False)),
        "hardware_id": str(merged.get("hardware_id") or ""),
        "os_id": str(merged.get("os_id") or ""),
        "cann_version_id": str(merged.get("cann_version_id") or ""),
        "driver_id": str(merged.get("driver_id") or ""),
        "driver_source": str(merged.get("driver_source") or ""),
    })
    if not profile["gpu_models"] or not profile["systems"]:
        raise ValueError("请至少选择一个 GPU 型号和系统版本")
    return profile


def save_profile(payload: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        profile = _validate(payload)
        if any(item.get("name") == profile["name"] for item in list_profiles()):
            raise ValueError("组合名称已存在")
        items = _load()
        items.append(profile)
        _save(items)
        return profile


def update_profile(profile_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        builtin = next((item for item in _DEFAULTS if item["id"] == profile_id), None)
        if builtin:
            profile = _validate(payload, builtin)
            overrides = json.loads(storage.get_setting(_OVERRIDES_KEY, "{}"))
            overrides[profile_id] = profile
            storage.set_setting(_OVERRIDES_KEY, json.dumps(overrides, ensure_ascii=False))
            return profile
        current = next((item for item in _load() if item.get("id") == profile_id), None)
        if not current:
            raise ValueError("该配置为内置配置，不能直接修改")
        profile = _validate(payload, current)
        _save([profile if item.get("id") == profile_id else item for item in _load()])
        return profile


def delete_profile(profile_id: str) -> bool:
    with _LOCK:
        if any(item.get("id") == profile_id for item in _DEFAULTS):
            deleted = set(json.loads(storage.get_setting(_DELETED_KEY, "[]")))
            deleted.add(profile_id)
            storage.set_setting(_DELETED_KEY, json.dumps(sorted(deleted), ensure_ascii=False))
            return True
        items = _load()
        remaining = [item for item in items if item.get("id") != profile_id]
        if len(remaining) == len(items):
            return False
        _save(remaining)
        return True
