"""通用 IPMI 客户端（ipmitool）配置与源码管理。"""

from __future__ import annotations

import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from . import config, operation_logs, storage

_KEY = "ipmi.client.config"
_ROOT = config.DATA_DIR / "ipmi_client"
_SOURCE = _ROOT / "source"

DEFAULTS = {
    "enabled": True,
    "source_url": "https://github.com/ipmitool/ipmitool",
    "branch": "master",
    "binary_path": "",
    "install_path": "/usr/local/sbin/ipmitool",
    "dependencies": "autoconf, automake, libtool, pkg-config, gcc, make, openssl-devel",
    "configure_command": "./autogen.sh && ./configure --prefix=/usr/local",
    "build_command": "make -j$(nproc)",
    "install_command": "make install",
    "verify_command": "ipmitool -V",
}


def get_settings() -> dict[str, Any]:
    try:
        import json

        saved = json.loads(storage.get_setting(_KEY, "{}"))
    except (TypeError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    return {**DEFAULTS, **{key: saved.get(key, value) for key, value in DEFAULTS.items()}}


def save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    import json

    settings = get_settings()
    for key in DEFAULTS:
        if key in payload:
            settings[key] = payload[key]
    settings["enabled"] = bool(settings["enabled"])
    settings["source_url"] = str(settings["source_url"]).strip()
    settings["branch"] = str(settings["branch"]).strip()
    if not settings["source_url"].startswith("https://"):
        raise ValueError("客户端源码地址必须使用 HTTPS")
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", settings["branch"]) or settings["branch"].startswith("-"):
        raise ValueError("源码分支名称不合法")
    for key in ("binary_path", "install_path", "dependencies", "configure_command", "build_command", "install_command", "verify_command"):
        settings[key] = str(settings[key] or "").strip()
    storage.set_setting(_KEY, json.dumps(settings, ensure_ascii=False))
    operation_logs.record("CONFIG", "ipmi-client", 200, 0, "通用 IPMI 客户端配置已保存")
    return settings


def detect() -> dict[str, Any]:
    settings = get_settings()
    binary = settings["binary_path"] or shutil.which("ipmitool") or ""
    version = ""
    error = ""
    if binary and Path(binary).is_file():
        try:
            result = subprocess.run([binary, "-V"], capture_output=True, text=True, timeout=10)
            version = (result.stdout or result.stderr).strip()
            if result.returncode != 0:
                error = version or f"ipmitool 检测失败（退出码 {result.returncode}）"
        except Exception as exc:
            error = str(exc)
    else:
        error = "未检测到 ipmitool，请填写本地二进制路径或先编译安装"
    return {
        "available": bool(binary and Path(binary).is_file() and not error),
        "binary_path": binary,
        "version": version,
        "source_imported": (_SOURCE / ".git").is_dir(),
        "source_path": str(_SOURCE),
        "error": error,
    }


def import_source() -> dict[str, Any]:
    settings = get_settings()
    git = shutil.which("git")
    if not git:
        raise RuntimeError("未找到 git，无法导入 ipmitool 源码")
    _ROOT.mkdir(parents=True, exist_ok=True)
    temporary = _ROOT / f"source-{uuid.uuid4().hex[:8]}"
    command = [git, "clone", "--depth", "1", "--branch", settings["branch"], settings["source_url"], str(temporary)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=900)
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "源码克隆失败").strip())
        if _SOURCE.exists():
            shutil.rmtree(_SOURCE)
        temporary.replace(_SOURCE)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)
    operation_logs.record("IMPORT", "ipmi-client-source", 200, 0, f"ipmitool 源码已导入：{settings['source_url']} ({settings['branch']})")
    return {"ok": True, "source_path": str(_SOURCE), "branch": settings["branch"], **detect()}
