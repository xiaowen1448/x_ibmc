from __future__ import annotations

import re
from typing import Any


def build_report(log: str, metrics: list[dict[str, Any]], duration_sec: int, exit_code: int) -> dict[str, Any]:
    samples: dict[int, list[dict[str, Any]]] = {}
    for metric in metrics:
        for gpu in metric.get("gpus") or []:
            try:
                index = int(gpu.get("index") or 0)
            except (TypeError, ValueError):
                continue
            samples.setdefault(index, []).append(gpu)
    statuses: dict[int, str] = {}
    for match in re.finditer(r"GPU\s+(\d+)\s*:\s*([A-Za-z_ -]+)", log or ""):
        status = match.group(2).strip().upper()
        if status.startswith("OK"):
            statuses[int(match.group(1))] = "OK"
        elif status.startswith("FAIL") or "ERROR" in status:
            statuses[int(match.group(1))] = "FAILED"
    iterations = [int(value) for value in re.findall(r"(?:Iteration| iteration)\s*[:#]?\s*(\d+)", log or "")]
    devices = []
    for index, values in sorted(samples.items()):
        utilization = [float(item.get("utilization") or 0) for item in values]
        memory_used = [float(item.get("memory_used_mb") or 0) for item in values]
        memory_total = [float(item.get("memory_total_mb") or 0) for item in values]
        temperature = [float(item.get("temperature_c") or 0) for item in values]
        power = [float(item.get("power_draw_w") or 0) for item in values]
        devices.append({
            "index": index,
            "status": statuses.get(index, "UNKNOWN" if exit_code else "OK"),
            "samples": len(values),
            "avg_utilization_percent": round(sum(utilization) / len(utilization), 2),
            "max_utilization_percent": round(max(utilization), 2),
            "avg_memory_used_mb": round(sum(memory_used) / len(memory_used), 2),
            "max_memory_used_mb": round(max(memory_used), 2),
            "memory_total_mb": round(max(memory_total), 2),
            "max_temperature_c": round(max(temperature), 2),
            "avg_power_w": round(sum(power) / len(power), 2) if any(power) else None,
        })
    for index, status in sorted(statuses.items()):
        if index not in samples:
            devices.append({"index": index, "status": status, "samples": 0})
    failed = [device["index"] for device in devices if device["status"] == "FAILED"]
    return {
        "engine": "gpu_burn",
        "parameters": {"duration_sec": duration_sec, "iterations": max(iterations, default=0)},
        "devices": devices,
        "results": {
            "device_count": len(devices),
            "failed_devices": failed,
            "errors": len(failed) + (1 if exit_code and not failed else 0),
            "exit_code": exit_code,
            "avg_utilization_percent": round(sum(float(item.get("avg_utilization_percent") or 0) for item in devices) / len(devices), 2) if devices else None,
            "max_temperature_c": max((float(item.get("max_temperature_c") or 0) for item in devices), default=None),
            "log_tail": (log or "")[-4000:],
        },
    }
