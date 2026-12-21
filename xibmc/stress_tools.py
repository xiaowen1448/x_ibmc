"""压力测试工具档案：源码、二进制、适配系统、依赖和硬件类型。"""

from __future__ import annotations

import json
import shlex
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import config, storage, storage_test, stress_sources

_KEY = "stress.tools"
_LOCK = threading.RLock()
_ROOT = config.DATA_DIR / "stress_tools"
TOOL_PRESETS = [
    {
        "id": "cpu-stress-ng-99",
        "name": "ARM CPU · 鲲鹏920 99%",
        "kinds": ["armcpu"],
        "tool": "stress-ng",
        "duration_min": 10,
        "percent": 99,
        "workers": 0,
        "cpu_method": "all",
        "system_types": ["linux", "openeuler", "kylin", "ubuntu", "centos", "redhat"],
        "dependencies": "stress-ng",
        "hardware_types": ["Kunpeng 920", "CPU", "Iluvatar MR-V100"],
        "command": "stress-ng --cpu {workers} --cpu-load {percent} --cpu-method {method} --timeout {duration}s --metrics-brief --nice 19",
        "result_fields": ["workers", "iterations", "duration_sec", "errors", "exit_code"],
        "sample_result": {"platform": "鲲鹏920 + openEuler 22.03 SP4 ARM64", "workers": 96, "bogo_ops": 10507694, "bogo_ops_per_sec": 17511.93, "real_time_sec": 600.03, "exit_code": 0},
        "source_log": "gpu-install-linux/host_10.24/results99/host99/host99_cpu_memory_stress.log",
    },
    {
        "id": "memory-stress-ng-99",
        "name": "内存 · 鲲鹏920 99%",
        "kinds": ["memory"],
        "tool": "memory-stress-ng",
        "duration_min": 10,
        "percent": 99,
        "workers": 1,
        "system_types": ["linux", "openeuler", "kylin", "ubuntu", "centos", "redhat"],
        "dependencies": "stress-ng",
        "hardware_types": ["Kunpeng 920", "Memory"],
        "command": "stress-ng --vm 1 --vm-bytes {percent}% --vm-method write --timeout {duration}s --metrics-brief --nice 19",
        "result_fields": ["allocated_mb", "verified_mb", "errors", "duration_sec", "exit_code"],
        "sample_result": {"platform": "鲲鹏920 + openEuler 22.03 SP4 ARM64", "total_memory_bytes": 1080574717952, "target_bytes": 982829789061, "max_rss_bytes": 982840213504, "cycles": 6, "exit_code": 0},
        "source_log": "gpu-install-linux/host_10.24/results99/host99/host99_host_memory_stress.log",
    },
    {
        "id": "gpu-cuda-driver-99",
        "name": "GPU · 鲲鹏920 + MR-V100 99%",
        "kinds": ["gpu"],
        "tool": "cuda-driver",
        "duration_min": 10,
        "percent": 99,
        "gpu_index": 0,
        "system_types": ["linux", "openeuler", "kylin", "ubuntu", "centos", "redhat"],
        "dependencies": "Python 3、libcuda.so.1、Iluvatar CoreX 或 NVIDIA 驱动",
        "hardware_types": ["Kunpeng 920", "Iluvatar MR-V100", "NVIDIA", "AMD"],
        "command": "python3 gpu_stress_worker.py --seconds {duration} --memory-percent {percent} --gpu-index {gpu_index}",
        "result_fields": ["devices[].index", "devices[].allocated_bytes", "devices[].iterations", "devices[].copied_bytes", "devices[].error"],
        "sample_result": {"platform": "鲲鹏920 + openEuler 22.03 SP4 ARM64", "device_count": 6, "memory_used_mib": 32570, "iterations_per_card": "6422~6539", "copied_gib_per_card": "401.38~408.69", "active_utilization_avg_percent": "86.54~96.15", "max_temperature_c": 75, "gpu_faults": 0, "exit_code": 0},
        "source_log": "gpu-install-linux/host_10.24/results99/host99/host99_gpu_stress.json",
    },
    {
        "id": "gpu-burn-99",
        "name": "GPU · gpu_burn 99%",
        "kinds": ["gpu"],
        "tool": "gpu_burn",
        "duration_min": 10,
        "percent": 99,
        "gpu_index": 0,
        "system_types": ["linux"],
        "dependencies": "gpu_burn、CUDA 驱动、计算能力兼容的 GPU",
        "hardware_types": ["NVIDIA", "AMD"],
        "command": "gpu_burn -d {duration}",
        "result_fields": ["exit_code", "output", "duration_sec"],
        "sample_result": {"exit_code": 0, "note": "gpu_burn 不提供显存百分比参数，99% 由工具自身负载策略决定"},
        "source_log": "gpu-install-linux/host_10.24/docs",
    },
    {
        "id": "cpu-stress-ng-100-30m",
        "name": "CPU · NVIDIA 平台 30 分钟满载",
        "kinds": ["x86cpu"],
        "tool": "stress-ng",
        "duration_min": 30,
        "percent": 100,
        "workers": 0,
        "cpu_method": "all",
        "system_types": ["ubuntu", "kylin", "openeuler", "centos", "redhat"],
        "dependencies": "stress-ng",
        "hardware_types": ["CPU", "NVIDIA H20-3e", "NVIDIA L20", "NVIDIA L40"],
        "command": "stress-ng --cpu {workers} --cpu-load {percent} --cpu-method {method} --timeout {duration}s --metrics-brief",
        "result_fields": ["workers", "iterations", "duration_sec", "errors", "exit_code"],
        "sample_result": {"platform": "8×H20-3e", "duration_min": 30, "gpu_errors": 0, "oom": 0, "exit_code": 0},
        "source_log": "gpu-install-linux/GPU驱动安装流程详解.md §7.3",
    },
    {
        "id": "memory-stress-ng-floor-95",
        "name": "内存 · 95% 保留 6GB",
        "kinds": ["memory"],
        "tool": "memory-stress-ng-floor",
        "duration_min": 30,
        "percent": 95,
        "workers": 16,
        "system_types": ["ubuntu", "kylin", "openeuler", "centos", "redhat"],
        "dependencies": "stress-ng、awk",
        "hardware_types": ["Memory"],
        "command": "mem_kb=$(awk '/MemTotal/ {print $2}' /proc/meminfo); use_kb=$((mem_kb*{percent}/100)); left_kb=$((mem_kb-use_kb)); [ $left_kb -lt 6291456 ] && use_kb=$((mem_kb-6291456)); stress-ng --vm 16 --vm-bytes $((use_kb/16))K --vm-keep --timeout {duration}s",
        "result_fields": ["target_bytes", "available_after_bytes", "oom_kills", "exit_code"],
        "sample_result": {"platform": "8×H20-3e", "available_after": "约 1.9 TiB", "oom_kills": 0, "exit_code": 0},
        "source_log": "gpu-install-linux/GPU驱动安装流程详解.md §7.2",
    },
    {
        "id": "gpu-nvidia-gpuburn-30m",
        "name": "GPU · NVIDIA H20/L20/L40 30 分钟",
        "kinds": ["gpu"],
        "tool": "gpu_burn",
        "duration_min": 30,
        "percent": 100,
        "gpu_index": 0,
        "system_types": ["ubuntu", "kylin"],
        "dependencies": "gpu_burn、CUDA Toolkit、NVIDIA 驱动；H20/NVSwitch 需 Fabric Manager",
        "hardware_types": ["NVIDIA H20-3e", "NVIDIA L20", "NVIDIA L40"],
        "command": "gpu_burn -d {duration}",
        "result_fields": ["exit_code", "gpu_utilization", "temperature_c", "power_w", "xid_errors", "ecc_errors"],
        "sample_result": {"device_count": 8, "utilization": "8/8 100%", "temperature_c": "60~68", "power_w": "471~490", "xid": 0, "ecc": 0, "exit_code": 0},
        "source_log": "gpu-install-linux/GPU驱动安装流程详解.md §7.3",
    },
    {
        "id": "gpu-musa-s3000",
        "name": "GPU · 摩尔线程 S3000 / MUSA",
        "kinds": ["gpu"],
        "tool": "musa-stress",
        "duration_min": 10,
        "percent": 90,
        "gpu_index": 0,
        "system_types": ["kylin"],
        "dependencies": "MUSA Toolkits 1.5.2、muDNN 2.3.1、GCC 9.4、musa-stress 二进制",
        "hardware_types": ["Moore Threads MTT S3000"],
        "command": "musa-stress -d {duration}",
        "result_fields": ["exit_code", "gpu_utilization", "temperature_c", "memory_used_mb", "musa_errors"],
        "sample_result": {"validation": "musaInfo 正常；mcc 编译 hello_musa 输出 2 + 3 = 5", "note": "项目暂无 S3000 压力测试结果，需部署 musa-stress 后执行"},
        "source_log": "gpu-install-linux/host_10.241/docs/toolkit_guide.md",
    },
]

for _preset in TOOL_PRESETS:
    _preset["kinds"] = stress_sources.normalize_kinds(_preset.get("kinds") or [], _preset.get("name") or "")


def _load() -> list[dict[str, Any]]:
    try:
        items = json.loads(storage.get_setting(_KEY, "[]"))
    except (TypeError, ValueError):
        return []
    if not isinstance(items, list):
        return []
    migrated = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item["kinds"] = stress_sources.normalize_kinds(item.get("kinds") or [], item.get("name") or "")
        commands = item.get("kind_commands") or {}
        if "gpu" in commands and "nvidia_gpu" not in commands:
            commands["nvidia_gpu"] = commands.pop("gpu")
            item["kind_commands"] = commands
        migrated.append(item)
    return migrated


def _save(items: list[dict[str, Any]]) -> None:
    storage.set_setting(_KEY, json.dumps(items, ensure_ascii=False))


def list_tools() -> list[dict[str, Any]]:
    with _LOCK:
        return [_public(item) for item in _load()]


def hidden_presets() -> set[str]:
    try:
        items = json.loads(storage.get_setting("stress.tools.hidden_presets", "[]"))
    except (TypeError, ValueError):
        items = []
    return {item for item in items if isinstance(item, str)} if isinstance(items, list) else set()


def hide_preset(preset_id: str) -> bool:
    if not any(item.get("id") == preset_id for item in TOOL_PRESETS):
        return False
    items = hidden_presets()
    items.add(preset_id)
    storage.set_setting("stress.tools.hidden_presets", json.dumps(sorted(items), ensure_ascii=False))
    return True


def get_tool(tool_id: str) -> dict[str, Any] | None:
    with _LOCK:
        item = next((entry for entry in _load() if entry.get("id") == tool_id), None)
        return _public(item) if item else None


def get_tool_internal(tool_id: str) -> dict[str, Any] | None:
    with _LOCK:
        item = next((entry for entry in _load() if entry.get("id") == tool_id), None)
        return _internal(item) if item else None


def _public(item: dict[str, Any]) -> dict[str, Any]:
    item = _with_source_profile(item)
    fields = item.get("result_fields") or []
    normalized_fields = [value.strip() for value in fields.split(",") if value.strip()] if isinstance(fields, str) else fields
    return {
        "id": item.get("id") or "",
        "name": item.get("name") or "",
        "description": item.get("description") or "",
        "system_types": item.get("system_types") or [],
        "dependencies": item.get("dependencies") or "",
        "hardware_types": item.get("hardware_types") or [],
        "command": item.get("command") or "{tool} -d {duration}",
        "kind_commands": item.get("kind_commands") or {},
        "build_command": item.get("build_command") or "",
        "install_script": item.get("install_script") or "",
        "uninstall_script": item.get("uninstall_script") or "",
        "install_timeout": int(item.get("install_timeout") or 1800),
        "uninstall_timeout": int(item.get("uninstall_timeout") or 300),
        "source_name": item.get("source_name") or "",
        "source_text": item.get("source_text") or "",
        "binary_name": item.get("binary_name") or "",
        "has_source": bool(item.get("source_path") or item.get("source_text")),
        "has_binary": bool(item.get("binary_path")),
        "kinds": item.get("kinds") or ["x86cpu"],
        "duration_min": int(item.get("duration_min") or 10),
        "cpu_duration_min": int(item.get("cpu_duration_min") or item.get("duration_min") or 10),
        "memory_duration_min": int(item.get("memory_duration_min") or item.get("duration_min") or 10),
        "percent": int(item.get("percent") or 99),
        "mem_mb": int(item.get("mem_mb") or 0),
        "workers": int(item.get("workers") or 0),
        "cpu_method": item.get("cpu_method") or "all",
        "gpu_index": int(item.get("gpu_index") or 0),
        "disk_options": item.get("disk_options") or {},
        "result_template_id": item.get("result_template_id") or "",
        "result_template_ids": item.get("result_template_ids") or ([item.get("result_template_id")] if item.get("result_template_id") else []),
        "result_fields": normalized_fields,
        "builtin_tool": item.get("builtin_tool") or "",
        "source_id": item.get("source_id") or "",
        "source_ids": item.get("source_ids") or ([item.get("source_id")] if item.get("source_id") else []),
        "gpu_profile_id": item.get("gpu_profile_id") or "",
        "host_id": item.get("host_id") or "",
        "created_at": item.get("created_at") or 0,
        "updated_at": item.get("updated_at") or 0,
    }


def _internal(item: dict[str, Any]) -> dict[str, Any]:
    item = _with_source_profile(item)
    result = dict(item)
    fields = result.get("result_fields") or []
    result["result_fields"] = [value.strip() for value in fields.split(",") if value.strip()] if isinstance(fields, str) else fields
    result["source_path"] = str(item.get("source_path") or "")
    result["binary_path"] = str(item.get("binary_path") or "")
    return result


def _with_source_profile(item: dict[str, Any]) -> dict[str, Any]:
    source = stress_sources.get_source(item.get("source_id") or "") if item.get("source_id") else None
    source_name = str((source or {}).get("name") or item.get("name") or "")
    profile = stress_sources.infer_source_profile(source_name)
    result = dict(item)
    if source:
        for key in ("dependencies", "build_command"):
            if profile.get(key):
                result[key] = profile[key]
        if profile.get("kind_commands"):
            result["kind_commands"] = dict(profile["kind_commands"])
            result["command"] = next(iter(profile["kind_commands"].values()))
    return result


def tool_source_variants(tool: dict[str, Any]) -> list[dict[str, Any]]:
    source_ids = tool.get("source_ids") or ([tool.get("source_id")] if tool.get("source_id") else [])
    if not source_ids:
        return [dict(tool)]
    variants: list[dict[str, Any]] = []
    for source_id in source_ids:
        source = stress_sources.get_source(source_id)
        variant = dict(tool)
        variant["source_id"] = source_id
        variant["source_ids"] = list(source_ids)
        variant["kinds"] = [kind for kind in tool.get("kinds") or [] if kind in (source or {}).get("kinds", [])]
        if not variant["kinds"]:
            continue
        variants.append(_with_source_profile(variant))
    return variants


def save_tool(payload: dict[str, Any], source_file: Any = None, binary_file: Any = None, tool_id: str = "") -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("工具名称不能为空")
    command = str(payload.get("command") or "{tool} -d {duration}").strip()
    kinds = payload.get("kinds") or []
    if isinstance(kinds, str):
        kinds = [kinds]
    if not kinds:
        raise ValueError("请至少选择一种测试类型")
    kinds = stress_sources.normalize_kinds(kinds, name)
    source_ids = payload.get("source_ids") or ([payload.get("source_id")] if payload.get("source_id") else [])
    if isinstance(source_ids, str):
        source_ids = [item.strip() for item in source_ids.split(",") if item.strip()]
    source_ids = list(dict.fromkeys(str(item) for item in source_ids if str(item)))
    result_template_id = str(payload.get("result_template_id") or "")
    result_template_ids = payload.get("result_template_ids") or ([result_template_id] if result_template_id else [])
    if isinstance(result_template_ids, str):
        result_template_ids = [item.strip() for item in result_template_ids.split(",") if item.strip()]
    result_template_ids = list(dict.fromkeys(str(item) for item in result_template_ids if str(item)))
    if not result_template_ids:
        from .stress_result_templates import list_templates

        template_kinds = {"cpu" if kind in {"cpu", "x86cpu", "armcpu"} else "gpu" if kind in {"nvidia_gpu", "ascend_gpu"} else kind for kind in kinds}
        result_template_ids = [item["id"] for item in list_templates() if item.get("enabled") and item.get("kind") in template_kinds]
    result_template_id = result_template_ids[0] if result_template_ids else result_template_id
    if not payload.get("builtin_tool") and "{tool}" not in command:
        raise ValueError("执行命令必须包含 {tool} 占位符")
    with _LOCK:
        items = _load()
        item = next((entry for entry in items if entry.get("id") == tool_id), None)
        now = time.time()
        if item is None:
            item = {"id": uuid.uuid4().hex[:12], "created_at": now}
            items.append(item)
        directory = _ROOT / item["id"]
        directory.mkdir(parents=True, exist_ok=True)
        item.update({
            "name": name,
            "description": str(payload.get("description") or "").strip(),
            "system_types": payload.get("system_types") or [],
            "dependencies": str(payload.get("dependencies") or "").strip(),
            "hardware_types": payload.get("hardware_types") or [],
            "command": command,
            "kind_commands": payload.get("kind_commands") or {},
            "build_command": str(payload.get("build_command") or "").strip(),
            "install_script": str(payload.get("install_script") or "").strip(),
            "uninstall_script": str(payload.get("uninstall_script") or "").strip(),
            "install_timeout": int(payload.get("install_timeout") or 1800),
            "uninstall_timeout": int(payload.get("uninstall_timeout") or 300),
            "source_text": str(payload.get("source_text") or ""),
            "kinds": kinds,
            "duration_min": int(payload.get("duration_min") or 10),
            "cpu_duration_min": int(payload.get("cpu_duration_min") or payload.get("duration_min") or 10),
            "memory_duration_min": int(payload.get("memory_duration_min") or payload.get("duration_min") or 10),
            "percent": int(payload.get("percent") or 99),
            "mem_mb": int(payload.get("mem_mb") or 0),
            "workers": int(payload.get("workers") or 0),
            "cpu_method": str(payload.get("cpu_method") or "all"),
            "gpu_index": int(payload.get("gpu_index") or 0),
            "disk_options": dict(payload.get("disk_options") or {}),
            "result_template_id": result_template_id,
            "result_template_ids": result_template_ids,
            "result_fields": [value.strip() for value in str(payload.get("result_fields") or "").split(",") if value.strip()] if isinstance(payload.get("result_fields"), str) else payload.get("result_fields") or [],
            "builtin_tool": str(payload.get("builtin_tool") or ""),
            "source_id": source_ids[0] if source_ids else "",
            "source_ids": source_ids,
            "gpu_profile_id": str(payload.get("gpu_profile_id") or ""),
            "host_id": str(payload.get("host_id") or ""),
            "updated_at": now,
        })
        if source_file is not None:
            source_name = Path(source_file.filename or "source").name
            source_path = directory / source_name
            with source_path.open("wb") as stream:
                shutil.copyfileobj(source_file.file, stream)
            item["source_path"] = str(source_path)
            item["source_name"] = source_name
        if binary_file is not None:
            binary_name = Path(binary_file.filename or "tool").name
            binary_path = directory / binary_name
            with binary_path.open("wb") as stream:
                shutil.copyfileobj(binary_file.file, stream)
            item["binary_path"] = str(binary_path)
            item["binary_name"] = binary_name
        _save(items)
        return _public(item)


def delete_tool(tool_id: str) -> bool:
    with _LOCK:
        items = _load()
        remaining = [item for item in items if item.get("id") != tool_id]
        if len(remaining) == len(items):
            return False
        _save(remaining)
        shutil.rmtree(_ROOT / tool_id, ignore_errors=True)
        return True


def update_tool_scripts(tool_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        items = _load()
        item = next((entry for entry in items if entry.get("id") == tool_id), None)
        if not item:
            raise KeyError("工具不存在")
        for key in ("install_script", "uninstall_script"):
            if key in payload:
                item[key] = str(payload.get(key) or "").strip()
        for key, default in (("install_timeout", 1800), ("uninstall_timeout", 300)):
            if key in payload:
                value = int(payload[key])
                if value < 1 or value > 86400:
                    raise ValueError(f"{key} 必须在 1 到 86400 秒之间")
                item[key] = value
        item["updated_at"] = time.time()
        _save(items)
        return _public(item)


def command_for(tool: dict[str, Any], remote_path: str, duration: int, kind: str, params: Any = None) -> str:
    options = getattr(params, "disk_options", {}) or {}
    source = stress_sources.get_source(tool.get("source_id") or "") if tool.get("source_id") else None
    tool_text = f"{tool.get('name')} {tool.get('source_name')} {(source or {}).get('name')} {tool.get('command')}".lower()
    if kind == "disk" and options and "fio" in tool_text:
        return storage_test.build_fio_command(remote_path, duration, options)
    command = (tool.get("kind_commands") or {}).get(kind) or tool["command"]
    return command.format(
        tool=remote_path,
        duration=duration,
        kind=kind,
        percent=getattr(params, "cpu_percent", 99) if kind == "cpu" else getattr(params, "mem_percent", 99),
        workers=getattr(params, "workers", 0) or "$(nproc)",
        method=getattr(params, "cpu_method", "all"),
        gpu_index=getattr(params, "gpu_index", 0) or "all",
    )
