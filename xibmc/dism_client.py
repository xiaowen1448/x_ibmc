"""DISM 工具配置、本地检测与源码管理。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from . import config, operation_logs, storage

_KEY = "dism.client.config"
_ROOT = config.DATA_DIR / "dism_client"
_SOURCE = _ROOT / "source"

DEFAULTS = {
    "enabled": True,
    "source_url": "https://github.com/Chuyu-Team/Dism-Multi-language",
    "branch": "master",
    "binary_path": "",
    "architecture": "x64",
    "working_directory": "",
    "log_path": "",
    "verify_command": "/?",
}


def get_settings() -> dict[str, Any]:
    try:
        saved = json.loads(storage.get_setting(_KEY, "{}"))
    except (TypeError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    return {**DEFAULTS, **{key: saved.get(key, value) for key, value in DEFAULTS.items()}}


def save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    for key in DEFAULTS:
        if key in payload:
            settings[key] = payload[key]
    settings["enabled"] = bool(settings["enabled"])
    settings["source_url"] = str(settings["source_url"]).strip()
    settings["branch"] = str(settings["branch"]).strip()
    if not settings["source_url"].startswith("https://"):
        raise ValueError("DISM 源码地址必须使用 HTTPS")
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", settings["branch"]) or settings["branch"].startswith("-"):
        raise ValueError("源码分支名称不合法")
    if settings["architecture"] not in ("x86", "x64", "arm64"):
        raise ValueError("DISM 架构仅支持 x86、x64、arm64")
    for key in ("binary_path", "working_directory", "log_path", "verify_command"):
        settings[key] = str(settings[key] or "").strip()
    storage.set_setting(_KEY, json.dumps(settings, ensure_ascii=False))
    operation_logs.record("CONFIG", "dism-client", 200, 0, "DISM 工具配置已保存")
    return settings


def _find_binary(configured: str) -> str:
    if configured:
        return configured
    for name in ("Dism.exe", "dism.exe"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in (
        Path("C:/Windows/System32/Dism.exe"),
        Path("C:/Windows/SysWOW64/Dism.exe"),
    ):
        if candidate.is_file():
            return str(candidate)
    return ""


def detect() -> dict[str, Any]:
    settings = get_settings()
    binary = _find_binary(settings["binary_path"])
    output = ""
    error = ""
    if binary and Path(binary).is_file():
        try:
            result = subprocess.run(
                [binary, settings["verify_command"] or "/?"],
                cwd=settings["working_directory"] or None,
                capture_output=True, text=True, timeout=15,
            )
            output = (result.stdout or result.stderr).strip()
            if result.returncode != 0:
                error = output or f"DISM 检测失败（退出码 {result.returncode}）"
        except Exception as exc:
            error = str(exc)
    else:
        error = "未检测到 Dism.exe，请填写本地程序路径"
    return {
        "available": bool(binary and Path(binary).is_file() and not error),
        "binary_path": binary,
        "version": output.splitlines()[0] if output else "",
        "output": output[-4000:],
        "source_imported": (_SOURCE / ".git").is_dir(),
        "source_path": str(_SOURCE),
        "error": error,
    }


def import_source() -> dict[str, Any]:
    settings = get_settings()
    git = shutil.which("git")
    if not git:
        raise RuntimeError("未找到 git，无法导入 DISM 源码")
    _ROOT.mkdir(parents=True, exist_ok=True)
    temporary = _ROOT / f"source-{uuid.uuid4().hex[:8]}"
    try:
        result = subprocess.run(
            [git, "clone", "--depth", "1", "--branch", settings["branch"], settings["source_url"], str(temporary)],
            capture_output=True, text=True, timeout=900,
        )
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "源码克隆失败").strip())
        if _SOURCE.exists():
            shutil.rmtree(_SOURCE)
        temporary.replace(_SOURCE)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)
    operation_logs.record("IMPORT", "dism-client-source", 200, 0, f"DISM 源码已导入：{settings['source_url']} ({settings['branch']})")
    return {"ok": True, "source_path": str(_SOURCE), "branch": settings["branch"], **detect()}
