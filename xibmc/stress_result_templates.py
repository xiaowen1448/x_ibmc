"""压力测试结果模板配置与报告渲染。"""

from __future__ import annotations

import html
import io
import json
import threading
import time
import uuid
from typing import Any

from . import storage, storage_charts

_KEY = "stress.result_templates"
_LOCK = threading.RLock()
_KINDS = {"cpu", "memory", "gpu", "disk"}
_FORMATS = {"json", "markdown", "html", "text", "xlsx"}
_FIELDS = {
    "cpu": ["summary", "cpu_model", "logical_cores", "utilization", "iterations", "errors", "duration", "logs"],
    "memory": ["summary", "memory_total", "memory_used", "allocated_bytes", "verified_mb", "errors", "duration", "logs"],
    "gpu": ["summary", "devices", "utilization", "temperature", "power", "memory", "errors", "duration", "logs"],
    "disk": ["summary", "device", "filesystem", "kernel", "fio_version", "parameters", "read_bandwidth", "write_bandwidth", "read_iops", "write_iops", "bandwidth", "iops", "read_latency", "write_latency", "latency", "p99", "p999", "data_volume", "consistency", "errors", "cpu", "utilization", "logs"],
}

_DEFAULTS = [
    {"id": "result-cpu", "name": "CPU 测试结果模板", "kind": "cpu", "format": "html", "title": "CPU 压力测试报告", "include_metadata": True, "include_result": False, "include_logs": False, "include_raw": False, "enabled": True, "fields": _FIELDS["cpu"]},
    {"id": "result-memory", "name": "内存测试结果模板", "kind": "memory", "format": "html", "title": "内存压力测试报告", "include_metadata": True, "include_result": False, "include_logs": False, "include_raw": False, "enabled": True, "fields": _FIELDS["memory"]},
    {"id": "result-gpu", "name": "GPU 测试结果模板", "kind": "gpu", "format": "html", "title": "GPU 压力测试报告", "include_metadata": True, "include_result": False, "include_logs": False, "include_raw": False, "enabled": True, "fields": _FIELDS["gpu"]},
    {"id": "result-storage", "name": "存储测试结果模板", "kind": "disk", "format": "xlsx", "title": "存储性能测试报告", "include_metadata": True, "include_result": False, "include_logs": False, "include_raw": False, "enabled": True, "fields": _FIELDS["disk"]},
]


def _load() -> list[dict[str, Any]]:
    try:
        items = json.loads(storage.get_setting(_KEY, "[]"))
    except (TypeError, ValueError):
        items = []
    if not isinstance(items, list):
        items = []
    if not any(item.get("id") == "result-cpu" for item in items):
        items = list(_DEFAULTS)
        storage.set_setting(_KEY, json.dumps(items, ensure_ascii=False))
    defaults = {item["id"]: item for item in _DEFAULTS}
    changed = False
    for item in items:
        item.setdefault("kinds", [item.get("kind")] if item.get("kind") in _KINDS else [])
        default = defaults.get(item.get("id"))
        if default:
            if item.get("format") in {"json", "markdown", "text"}:
                item["format"] = default["format"]
                changed = True
            merged_fields = list(dict.fromkeys([*default["fields"], *(item.get("fields") or [])]))
            merged_fields = [field for field in merged_fields if field != "as_ssd"]
            if item.get("fields") != merged_fields:
                item["fields"] = merged_fields
                changed = True
            changed = True
        if default:
            item.setdefault("include_result", False)
            item["include_logs"] = False
            changed = True
    if changed:
        storage.set_setting(_KEY, json.dumps(items, ensure_ascii=False))
    return [item for item in items if isinstance(item, dict)]


def _save(items: list[dict[str, Any]]) -> None:
    storage.set_setting(_KEY, json.dumps(items, ensure_ascii=False))


def list_templates() -> list[dict[str, Any]]:
    with _LOCK:
        return list(_load())


def get_template(template_id: str) -> dict[str, Any] | None:
    return next((item for item in list_templates() if item.get("id") == template_id), None)


def default_for_kind(kind: str) -> dict[str, Any] | None:
    if kind in {"cpu", "x86cpu", "armcpu"}:
        kind = "cpu"
    elif kind in {"nvidia_gpu", "ascend_gpu"}:
        kind = "gpu"
    return next((item for item in list_templates() if item.get("enabled") and kind in (item.get("kinds") or [item.get("kind")])), None)


def default_for_kinds(kinds: list[str]) -> dict[str, Any] | None:
    for kind in kinds:
        template = default_for_kind(kind)
        if template:
            return template
    return None


def resolve_run_template(run: Any, kinds: list[str] | None = None) -> dict[str, Any] | None:
    payload = getattr(run, "payload", {}) or {}
    candidates = [str(payload.get("result_template_id") or "")]
    try:
        from . import stress_hosts, stress_tools

        tool = stress_tools.get_tool(str(payload.get("tool") or ""))
        if tool:
            candidates.append(str(tool.get("result_template_id") or ""))
            candidates.extend(str(item) for item in (tool.get("result_template_ids") or []) if item)
        host = stress_hosts.get_host(str(getattr(run, "host_id", "") or "")) if getattr(run, "host_id", "") else None
        if host:
            candidates.append(str(host.get("result_template_id") or ""))
    except Exception:
        pass
    for template_id in candidates:
        template = get_template(template_id)
        if template:
            return template
    return default_for_kinds(kinds or [])


def resolve_run_templates(run: Any, kinds: list[str] | None = None) -> list[dict[str, Any]]:
    selected = kinds or []
    single = resolve_run_template(run, selected)
    if single and all(kind in (single.get("kinds") or [single.get("kind")]) for kind in selected):
        return [single]
    payload = getattr(run, "payload", {}) or {}
    try:
        from . import stress_tools
        tool = stress_tools.get_tool(str(payload.get("tool") or "")) or {}
    except Exception:
        tool = {}
    explicit = [str(payload.get("result_template_id") or "")]
    explicit.extend(str(item) for item in (tool.get("result_template_ids") or []) if item)
    resolved: list[dict[str, Any]] = []
    for kind in selected:
        template = next((get_template(item) for item in explicit if get_template(item) and kind in (get_template(item).get("kinds") or [get_template(item).get("kind")])), None)
        template = template or default_for_kind(kind)
        if template and template.get("id") not in [item.get("id") for item in resolved]:
            resolved.append(template)
    return resolved


def _validate(payload: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
    name = str(payload.get("name") or (current or {}).get("name") or "").strip()
    if not name:
        raise ValueError("模板名称不能为空")
    kinds = payload.get("kinds") or (current or {}).get("kinds") or [payload.get("kind") or (current or {}).get("kind") or ""]
    if isinstance(kinds, str):
        kinds = [kinds]
    kinds = list(dict.fromkeys(str(item) for item in kinds if str(item) in _KINDS))
    if not kinds:
        raise ValueError("无效的模板测试类型")
    kind = kinds[0]
    report_format = str(payload.get("format") or (current or {}).get("format") or "json")
    if report_format not in _FORMATS:
        raise ValueError("无效的导出格式")
    allowed_fields = list(dict.fromkeys(field for item in kinds for field in _FIELDS[item]))
    fields = payload.get("fields", (current or {}).get("fields") or allowed_fields)
    if isinstance(fields, str):
        fields = [item.strip() for item in fields.split(",") if item.strip()]
    fields = [str(item) for item in fields if str(item) in allowed_fields]
    return {
        "name": name,
        "kind": kind,
        "kinds": kinds,
        "format": report_format,
        "title": str(payload.get("title") or (current or {}).get("title") or name).strip(),
        "include_metadata": bool(payload.get("include_metadata", (current or {}).get("include_metadata", True))),
        "include_result": bool(payload.get("include_result", (current or {}).get("include_result", False))),
        "include_logs": bool(payload.get("include_logs", (current or {}).get("include_logs", False))),
        "include_raw": bool(payload.get("include_raw", (current or {}).get("include_raw", False))),
        "enabled": bool(payload.get("enabled", (current or {}).get("enabled", True))),
        "fields": fields,
    }


def save_template(payload: dict[str, Any], template_id: str = "") -> dict[str, Any]:
    data = _validate(payload)
    with _LOCK:
        items = _load()
        item = next((entry for entry in items if entry.get("id") == template_id), None)
        if item is None:
            item = {"id": uuid.uuid4().hex[:12], "created_at": time.time()}
            items.insert(0, item)
        item.update(data)
        item["updated_at"] = time.time()
        _save(items)
        return item


def delete_template(template_id: str) -> bool:
    with _LOCK:
        items = _load()
        remaining = [item for item in items if item.get("id") != template_id]
        if len(remaining) == len(items):
            return False
        _save(remaining)
        return True


def _report_data(run: Any, host: dict[str, Any] | None, template: dict[str, Any]) -> dict[str, Any]:
    detail = run.summary()
    detail["params"] = {**run.params.__dict__, "password": ""}
    result = dict(run.result or {})
    report = result.get("storage_report")
    if isinstance(report, dict) and report.get("raw_fio") and "read_bandwidth_mib_s" not in (report.get("results") or {}):
        from . import storage_test

        result["storage_report"] = storage_test.parse_report(
            json.dumps(report["raw_fio"], ensure_ascii=False),
            report.get("parameters") or {},
            {
                "device_model": (report.get("device") or {}).get("model"),
                "device_serial": (report.get("device") or {}).get("serial"),
                "filesystem": (report.get("device") or {}).get("filesystem"),
                "source_device": (report.get("device") or {}).get("source_device"),
                "mountpoint": (report.get("device") or {}).get("mountpoint"),
                "raw_device": (report.get("device") or {}).get("raw_device"),
                "kernel_version": (report.get("device") or {}).get("kernel_version"),
                "fio_version": (report.get("device") or {}).get("fio_version"),
            },
            int((report.get("parameters") or {}).get("duration_sec") or run.params.duration_min * 60),
        )
    data: dict[str, Any] = {
        "template": template,
        "selected_fields": template.get("fields") or [],
        "title": template.get("title") or template.get("name"),
        "generated_at": time.time(),
        "run": {key: detail.get(key) for key in ("id", "hostname", "host", "kinds", "status", "started_at", "finished_at", "duration_min", "command", "elapsed_sec")},
        "result": result if template.get("include_result") else {},
        "storage_report": result.get("storage_report"),
        "gpu_report": result.get("gpu_report"),
        "performance_summary": {kind: values for kind, values in _performance_summary(run).items() if kind in (template.get("kinds") or [template.get("kind")])},
    }
    if report:
        data["storage_charts"] = storage_charts.build_chart_data(report)
    if template.get("include_metadata"):
        data["host"] = {key: (host or {}).get(key) for key in ("id", "name", "host", "system_type", "distro", "os_version", "arch")}
    if template.get("include_logs"):
        data["logs"] = run.logs
    if not template.get("include_raw"):
        report = data["result"].get("storage_report")
        if isinstance(report, dict):
            report.pop("raw_fio", None)
    return data


def _performance_summary(run: Any) -> dict[str, Any]:
    kinds = run.summary().get("kinds") or []
    results = (run.result or {}).get("kinds") or {}
    metrics = run.metrics or []
    summary: dict[str, Any] = {}
    for kind in kinds:
        item = results.get(kind) or {}
        if kind in {"cpu", "x86cpu", "armcpu"}:
            cpu_values = [float(metric.get("cpu_percent") or 0) for metric in metrics]
            summary["cpu"] = {
                "workers": item.get("workers"),
                "iterations": item.get("iterations"),
                "errors": item.get("errors", 0),
                "duration_sec": item.get("duration_sec", run.params.duration_min * 60),
                "avg_cpu_percent": round(sum(cpu_values) / len(cpu_values), 2) if cpu_values else None,
                "max_cpu_percent": round(max(cpu_values), 2) if cpu_values else None,
                "exit_code": item.get("exit_code"),
            }
        elif kind == "memory":
            memory_values = [float(metric.get("memory_used_bytes") or 0) / max(1, float(metric.get("memory_total_bytes") or 0)) * 100 for metric in metrics]
            summary["memory"] = {
                "allocated_mb": item.get("allocated_mb"),
                "allocated_bytes": item.get("allocated_bytes"),
                "verified_mb": item.get("verified_mb"),
                "errors": item.get("errors", 0),
                "duration_sec": item.get("duration_sec", run.params.duration_min * 60),
                "avg_memory_percent": round(sum(memory_values) / len(memory_values), 2) if memory_values else None,
                "max_memory_percent": round(max(memory_values), 2) if memory_values else None,
                "exit_code": item.get("exit_code"),
            }
        elif kind in {"gpu", "nvidia_gpu", "ascend_gpu"}:
            gpu_metrics = [gpu for metric in metrics for gpu in (metric.get("gpus") or [])]
            gpu_report = item.get("gpu_report") or (run.result or {}).get("gpu_report") or {}
            gpu_results = gpu_report.get("results") or {}
            summary["gpu"] = {
                "devices": gpu_results.get("device_count", len({gpu.get("index") for gpu in gpu_metrics})),
                "avg_utilization_percent": gpu_results.get("avg_utilization_percent", round(sum(float(gpu.get("utilization") or 0) for gpu in gpu_metrics) / len(gpu_metrics), 2) if gpu_metrics else None),
                "max_temperature_c": gpu_results.get("max_temperature_c", max((float(gpu.get("temperature_c") or 0) for gpu in gpu_metrics), default=None)),
                "avg_memory_used_mb": round(sum(float(gpu.get("memory_used_mb") or 0) for gpu in gpu_metrics) / len(gpu_metrics), 2) if gpu_metrics else None,
                "failed_devices": gpu_results.get("failed_devices", []),
                "errors": gpu_results.get("errors", 0),
                "duration_sec": item.get("duration_sec", run.params.duration_min * 60),
                "exit_code": item.get("exit_code"),
            }
    return summary


def _markdown(data: dict[str, Any]) -> str:
    run = data["run"]
    lines = [f"# {data['title']}", "", f"- 任务 ID：{run.get('id')}", f"- 主机：{run.get('hostname') or run.get('host')}", f"- 测试类型：{', '.join(run.get('kinds') or [])}", f"- 状态：{run.get('status')}", f"- 开始时间：{run.get('started_at')}", f"- 结束时间：{run.get('finished_at')}", ""]
    gpu_report = data.get("gpu_report")
    if gpu_report:
        lines += ["## GPU 压力测试结果", "", "| GPU | 状态 | 平均利用率 | 最大利用率 | 平均显存 (MiB) | 最高温度 (°C) | 平均功耗 (W) |", "|---|---|---:|---:|---:|---:|---:|"]
        for device in gpu_report.get("devices") or []:
            values = [device.get("index"), device.get("status"), device.get("avg_utilization_percent"), device.get("max_utilization_percent"), device.get("avg_memory_used_mb"), device.get("max_temperature_c"), device.get("avg_power_w")]
            lines.append("| " + " | ".join(str(value if value is not None else "-") for value in values) + " |")
        results = gpu_report.get("results") or {}
        lines += ["", f"- 失败设备：{results.get('failed_devices') or '无'}", f"- 错误数：{results.get('errors', 0)}", f"- 退出码：{results.get('exit_code')}", ""]
    storage_report = data.get("storage_report")
    if storage_report:
        lines += ["## 存储性能结果", "", "| 指标 | 数值 |", "|---|---|"]
        for label, key in (("读速度 (MiB/s)", "read_bandwidth_mib_s"), ("写速度 (MiB/s)", "write_bandwidth_mib_s"), ("读 IOPS", "read_iops"), ("写 IOPS", "write_iops"), ("读数据量 (GiB)", "read_total_gib"), ("写数据量 (GiB)", "write_total_gib"), ("读平均延迟 (ms)", "read_avg_latency_ms"), ("写平均延迟 (ms)", "write_avg_latency_ms"), ("读 P99 (ms)", "read_p99_latency_ms"), ("写 P99 (ms)", "write_p99_latency_ms"), ("总带宽 (MiB/s)", "bandwidth_mib_s"), ("总 IOPS", "iops"), ("平均延迟 (ms)", "avg_latency_ms"), ("P99 (ms)", "p99_latency_ms"), ("P99.9 (ms)", "p999_latency_ms"), ("带宽范围 (MiB/s)", "bw_range"), ("IOPS 范围", "iops_range"), ("错误数", "errors"), ("CPU 使用率 (%)", "cpu_percent"), ("设备利用率 (%)", "device_utilization_percent")):
            lines.append(f"| {label} | {storage_report.get('results', {}).get(key)} |")
        if (storage_report.get("results") or {}).get("engine_warning"):
            lines.append(f"| 引擎说明 | {storage_report['results']['engine_warning']} |")
        lines.append("")
        as_ssd = storage_report.get("as_ssd") or {}
        if as_ssd.get("enabled") and as_ssd.get("tests"):
            selected = (storage_report.get("parameters") or {}).get("result_metrics") or ["bandwidth", "iops", "access_time"]
            metric_columns = {
                "bandwidth": ("带宽 (MiB/s)", "bandwidth_mib_s"),
                "iops": ("IOPS", "iops"),
                "access_time": ("平均延迟 (ms)", "avg_latency_ms"),
                "p99_latency": ("P99 (ms)", "p99_latency_ms"),
                "p999_latency": ("P99.9 (ms)", "p999_latency_ms"),
                "errors": ("错误数", "errors"),
                "cpu_utilization": ("CPU (%)", "cpu_percent"),
                "device_utilization": ("util (%)", "device_utilization_percent"),
            }
            headers = ["测试项目", "块大小", "numjobs", "iodepth"] + [metric_columns[item][0] for item in selected if item in metric_columns] + ["说明"]
            if "stability" in selected:
                headers += ["BW 波动 (%)", "IOPS 波动 (%)", "持续写带宽 (MiB/s)"]
            lines += ["### 测试项目明细", "", "| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
            for test in as_ssd.get("tests") or []:
                values = [test.get("label"), test.get("block_size"), test.get("numjobs"), test.get("iodepth")]
                values += [test.get(metric_columns[item][1]) for item in selected if item in metric_columns]
                if "stability" in selected:
                    values += [test.get("iops_stability_percent"), test.get("sustained_bw_mib_s")]
                values.append(test.get("metrics_note") or "")
                lines.append("| " + " | ".join(str(value) for value in values) + " |")
            lines.append("")
        chart_data = storage_charts.build_chart_data(storage_report)
        lines += ["## 图表清单", "", "| 编号 | 图表名称 | 图表类型 | 展示内容 |", "|---|---|---|---|"]
        for chart in chart_data["charts"]:
            lines.append(f"| {chart['id']} | {chart['title']} | {chart['type']} | {chart['content']} |")
        lines.append("")
        if chart_data["c03"]["depths"]:
            lines += ["### C03/C04 队列深度曲线数据", "", "| QD | 读 IOPS | 写 IOPS | 读 BW | 写 BW | 读平均延迟 | 写平均延迟 | 读 P99 | 写 P99 |", "|---|---|---|---|---|---|---|---|---|"]
            for index, depth in enumerate(chart_data["c03"]["depths"]):
                values = [depth, chart_data["c03"]["read_iops"][index], chart_data["c03"]["write_iops"][index], chart_data["c03"]["read_bandwidth"][index], chart_data["c03"]["write_bandwidth"][index], chart_data["c04"]["read_avg"][index], chart_data["c04"]["write_avg"][index], chart_data["c04"]["read_p99"][index], chart_data["c04"]["write_p99"][index]]
                lines.append("| " + " | ".join(str(value) for value in values) + " |")
            lines.append("")
    elif data.get("result"):
        lines += ["## 测试结果", "", "```json", json.dumps(data["result"], ensure_ascii=False, indent=2), "```", ""]
    if data.get("logs"):
        lines += ["## 执行日志", "", "```text", "\n".join(data["logs"]), "```", ""]
    return "\n".join(lines)


def _html(data: dict[str, Any]) -> str:
    run = data["run"]
    storage_report = data.get("storage_report")
    rows = ""
    if storage_report:
        device = storage_report.get("device") or {}
        params = storage_report.get("parameters") or {}
        results = storage_report.get("results") or {}
        for label, value in (("设备型号", device.get("model")), ("序列号", device.get("serial")), ("文件系统", device.get("filesystem")), ("内核版本", device.get("kernel_version")), ("fio 版本", device.get("fio_version")), ("读写模式", params.get("rw")), ("块大小", params.get("bs")), ("iodepth", params.get("iodepth")), ("numjobs", params.get("numjobs")), ("模式", params.get("direct_mode")), ("读速度 (MiB/s)", results.get("read_bandwidth_mib_s")), ("写速度 (MiB/s)", results.get("write_bandwidth_mib_s")), ("读 IOPS", results.get("read_iops")), ("写 IOPS", results.get("write_iops")), ("读数据量 (GiB)", results.get("read_total_gib")), ("写数据量 (GiB)", results.get("write_total_gib")), ("读平均延迟 (ms)", results.get("read_avg_latency_ms")), ("写平均延迟 (ms)", results.get("write_avg_latency_ms")), ("读 P99 (ms)", results.get("read_p99_latency_ms")), ("写 P99 (ms)", results.get("write_p99_latency_ms")), ("总带宽 (MiB/s)", results.get("bandwidth_mib_s")), ("总 IOPS", results.get("iops")), ("平均延迟 (ms)", results.get("avg_latency_ms")), ("P99 (ms)", results.get("p99_latency_ms")), ("P99.9 (ms)", results.get("p999_latency_ms")), ("带宽范围 (MiB/s)", f"{results.get('bw_min_mib_s')} ~ {results.get('bw_max_mib_s')}"), ("IOPS 范围", f"{results.get('iops_min')} ~ {results.get('iops_max')}"), ("错误数", results.get("errors")), ("CPU 使用率 (%)", results.get("cpu_percent")), ("设备利用率 (%)", results.get("device_utilization_percent"))):
            if label in {"读写模式", "块大小", "iodepth", "numjobs"} and value is None:
                continue
            rows += f"<tr><th>{html.escape(str(label))}</th><td>{html.escape(str(value if value is not None else '未获取'))}</td></tr>"
        if results.get("engine_warning"):
            rows += f"<tr><th>引擎说明</th><td>{html.escape(results['engine_warning'])}</td></tr>"
        rows += f"<tr><th>已选测试项目</th><td>{html.escape(', '.join(params.get('as_ssd_tests') or []))}</td></tr>"
        rows += f"<tr><th>已选结果指标</th><td>{html.escape(', '.join(params.get('result_metrics') or []))}</td></tr>"
        as_ssd = storage_report.get("as_ssd") or {}
        if as_ssd.get("enabled"):
            rows += f"<tr><th>{html.escape(str(data['template'].get('name') or '存储测试汇总'))}</th><td>所选测试项目汇总</td></tr>"
            for test in as_ssd.get("tests") or []:
                metrics = []
                if "bandwidth" in (storage_report.get("parameters") or {}).get("result_metrics", []):
                    metrics.append(f"{test.get('bandwidth_mib_s')} MiB/s")
                if "iops" in (storage_report.get("parameters") or {}).get("result_metrics", []):
                    metrics.append(f"{test.get('iops')} IOPS")
                if "access_time" in (storage_report.get("parameters") or {}).get("result_metrics", []):
                    metrics.append(f"{test.get('avg_latency_ms')} ms")
                if "p99_latency" in (storage_report.get("parameters") or {}).get("result_metrics", []):
                    metrics.append(f"P99 {test.get('p99_latency_ms')} ms")
                if "p999_latency" in (storage_report.get("parameters") or {}).get("result_metrics", []):
                    metrics.append(f"P99.9 {test.get('p999_latency_ms')} ms")
                if "errors" in (storage_report.get("parameters") or {}).get("result_metrics", []):
                    metrics.append(f"错误 {test.get('errors')}")
                if "cpu_utilization" in (storage_report.get("parameters") or {}).get("result_metrics", []):
                    metrics.append(f"CPU {test.get('cpu_percent')}%")
                if "device_utilization" in (storage_report.get("parameters") or {}).get("result_metrics", []):
                    metrics.append(f"util {test.get('device_utilization_percent')}%")
                if "stability" in (storage_report.get("parameters") or {}).get("result_metrics", []):
                    metrics.append(f"BW 波动 {test.get('bw_stability_percent')}% / IOPS 波动 {test.get('iops_stability_percent')}%")
                if test.get("sustained_bw_mib_s") is not None:
                    metrics.append(f"持续写 {test.get('sustained_bw_mib_s')} MiB/s")
                if test.get("metrics_note"):
                    metrics.append(test["metrics_note"])
                detail = f"（{test.get('block_size') or '-'}，jobs={test.get('numjobs') or 1}，depth={test.get('iodepth') or 1}）"
                rows += f"<tr><th>{html.escape(str(test.get('label')))}</th><td>{html.escape(' · '.join(metrics))} {detail}</td></tr>"
    elif data.get("gpu_report"):
        gpu_report = data["gpu_report"]
        rows += "<tr><th>GPU 压力测试结果</th><td>逐卡结果</td></tr>"
        rows += "<tr><th>测试引擎</th><td>gpu_burn</td></tr>"
        rows += f"<tr><th>失败设备</th><td>{html.escape(str((gpu_report.get('results') or {}).get('failed_devices') or '无'))}</td></tr>"
        for device in gpu_report.get("devices") or []:
            label = f"GPU {device.get('index')} · {device.get('status')}"
            value = f"平均利用率 {device.get('avg_utilization_percent')}% / 最高温度 {device.get('max_temperature_c')}°C / 平均显存 {device.get('avg_memory_used_mb')} MiB / 平均功耗 {device.get('avg_power_w')} W"
            rows += f"<tr><th>{html.escape(label)}</th><td>{html.escape(str(value))}</td></tr>"
    elif data.get("performance_summary"):
        for kind, values in data["performance_summary"].items():
            for key, value in values.items():
                rows += f"<tr><th>{html.escape(f'{kind} · {key}')}</th><td>{html.escape(str(value if value is not None else '未获取'))}</td></tr>"
    result_section = f"<h2>执行结果</h2><pre>{html.escape(json.dumps(data['result'], ensure_ascii=False, indent=2))}</pre>" if data.get("result") else ""
    logs = "<pre class='logs'>" + html.escape("\n".join(data.get("logs") or [])) + "</pre>" if data.get("logs") else ""
    logs_section = f"<h2>执行日志</h2>{logs}" if logs else ""
    charts = storage_charts.render_html(storage_report)
    return f"""<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><title>{html.escape(data['title'])}</title><style>body{{font-family:Arial,'Microsoft YaHei',sans-serif;margin:32px;color:#222}}h1{{border-bottom:2px solid #1677ff;padding-bottom:12px}}table{{border-collapse:collapse;width:100%;margin:20px 0}}th,td{{border:1px solid #ddd;padding:9px;text-align:left}}th{{background:#f5f7fa;width:220px}}pre{{background:#1e1e1e;color:#d4d4d4;padding:16px;overflow:auto;max-height:520px}}.meta{{color:#666}}</style></head><body><h1>{html.escape(data['title'])}</h1><div class='meta'>任务 ID：{html.escape(str(run.get('id')))} · 主机：{html.escape(str(run.get('hostname') or run.get('host')))} · 类型：{html.escape(', '.join(run.get('kinds') or []))} · 状态：{html.escape(str(run.get('status')))}</div><table>{rows}</table>{charts}{result_section}{logs_section}</body></html>"""


def _excel(data: dict[str, Any]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    workbook = Workbook()
    summary = workbook.active
    summary.title = "测试汇总"
    summary.append(["项目", "内容"])
    summary.append(["报告标题", data["title"]])
    summary.append(["任务 ID", data["run"].get("id")])
    summary.append(["主机", data["run"].get("hostname") or data["run"].get("host")])
    summary.append(["测试类型", ", ".join(data["run"].get("kinds") or [])])
    summary.append(["状态", data["run"].get("status")])
    summary.append(["开始时间", data["run"].get("started_at")])
    summary.append(["结束时间", data["run"].get("finished_at")])
    storage_report = data.get("storage_report")
    if storage_report:
        sheet = workbook.create_sheet("存储性能")
        sheet.append(["指标", "数值"])
        for key, value in (storage_report.get("device") or {}).items():
            sheet.append([f"设备-{key}", value])
        for key, value in (storage_report.get("results") or {}).items():
            sheet.append([key, value])
        parameter_sheet = workbook.create_sheet("测试参数")
        parameter_sheet.append(["参数", "值"])
        for key, value in (storage_report.get("parameters") or {}).items():
            parameter_sheet.append([key, json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value])
    gpu_report = data.get("gpu_report")
    if gpu_report:
        sheet = workbook.create_sheet("GPU压力测试")
        sheet.append(["GPU", "状态", "样本数", "平均利用率%", "最大利用率%", "平均显存MiB", "最高温度C", "平均功耗W"])
        for device in gpu_report.get("devices") or []:
            sheet.append([device.get("index"), device.get("status"), device.get("samples"), device.get("avg_utilization_percent"), device.get("max_utilization_percent"), device.get("avg_memory_used_mb"), device.get("max_temperature_c"), device.get("avg_power_w")])
        sheet.append([])
        for key, value in (gpu_report.get("results") or {}).items():
            sheet.append([key, json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value])
    if data.get("performance_summary"):
        performance_sheet = workbook.create_sheet("性能汇总")
        performance_sheet.append(["测试类型", "指标", "数值"])
        for kind, values in data["performance_summary"].items():
            for key, value in values.items():
                performance_sheet.append([kind, key, json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value])
    if storage_report:
        as_ssd = storage_report.get("as_ssd") or {}
        if as_ssd.get("enabled"):
            sheet_name = f"{data['template'].get('name') or '测试项目'}汇总"[:31]
            as_sheet = workbook.create_sheet(sheet_name)
            selected_metrics = (storage_report.get("parameters") or {}).get("result_metrics") or ["bandwidth", "iops", "access_time"]
            headers = ["测试项目", "块大小", "numjobs", "iodepth", "说明"]
            if "bandwidth" in selected_metrics:
                headers.append("带宽 (MiB/s)")
            if "iops" in selected_metrics:
                headers.append("IOPS")
            if "access_time" in selected_metrics:
                headers.append("平均延迟 (ms)")
            if "p99_latency" in selected_metrics:
                headers.append("P99 (ms)")
            if "p999_latency" in selected_metrics:
                headers.append("P99.9 (ms)")
            if "errors" in selected_metrics:
                headers.append("错误数")
            if "cpu_utilization" in selected_metrics:
                headers.append("CPU 利用率 (%)")
            if "device_utilization" in selected_metrics:
                headers.append("磁盘利用率 (%)")
            if "stability" in selected_metrics:
                headers += ["BW 波动 (%)", "IOPS 波动 (%)", "持续写带宽 (MiB/s)"]
            as_sheet.append(headers)
            for test in as_ssd.get("tests") or []:
                row = [test.get("label"), test.get("block_size"), test.get("numjobs"), test.get("iodepth"), test.get("metrics_note") or ""]
                if "bandwidth" in selected_metrics:
                    row.append(test.get("bandwidth_mib_s"))
                if "iops" in selected_metrics:
                    row.append(test.get("iops"))
                if "access_time" in selected_metrics:
                    row.append(test.get("avg_latency_ms"))
                if "p99_latency" in selected_metrics:
                    row.append(test.get("p99_latency_ms"))
                if "p999_latency" in selected_metrics:
                    row.append(test.get("p999_latency_ms"))
                if "errors" in selected_metrics:
                    row.append(test.get("errors"))
                if "cpu_utilization" in selected_metrics:
                    row.append(test.get("cpu_percent"))
                if "device_utilization" in selected_metrics:
                    row.append(test.get("device_utilization_percent"))
                if "stability" in selected_metrics:
                    row += [test.get("bw_stability_percent"), test.get("iops_stability_percent"), test.get("sustained_bw_mib_s")]
                as_sheet.append(row)
    if data.get("result"):
        sheet = workbook.create_sheet("执行结果")
        sheet.append(["结果", json.dumps(data["result"], ensure_ascii=False, indent=2)])
    if data.get("logs"):
        sheet = workbook.create_sheet("执行日志")
        for line in data["logs"]:
            sheet.append([line])
    header_fill = PatternFill("solid", fgColor="1677FF")
    for sheet in workbook.worksheets:
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
        sheet.freeze_panes = "A2"
        for column in sheet.columns:
            values = [str(cell.value or "") for cell in column]
            sheet.column_dimensions[column[0].column_letter].width = min(80, max(14, max(map(len, values), default=14) + 2))
    if storage_report:
        storage_charts.add_to_excel(workbook, storage_report)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def render_report(run: Any, host: dict[str, Any] | None, template: dict[str, Any]) -> tuple[str, str, str | bytes]:
    data = _report_data(run, host, template)
    report_format = template.get("format") or "json"
    if report_format == "markdown":
        return "text/markdown; charset=utf-8", "md", _markdown(data)
    if report_format == "html":
        return "text/html; charset=utf-8", "html", _html(data)
    if report_format == "text":
        return "text/plain; charset=utf-8", "txt", _markdown(data)
    if report_format == "xlsx":
        return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx", _excel(data)
    return "application/json; charset=utf-8", "json", json.dumps(data, ensure_ascii=False, indent=2)


def render_run_report(run: Any, host: dict[str, Any] | None, kinds: list[str], report_format: str = "") -> tuple[str, str, str | bytes]:
    templates = resolve_run_templates(run, kinds)
    if report_format:
        templates = [{**item, "format": report_format} for item in templates]
    if not templates:
        return "application/json; charset=utf-8", "json", json.dumps({"run": run.summary(), "result": run.result}, ensure_ascii=False, indent=2)
    if len(templates) == 1:
        return render_report(run, host, templates[0])
    rendered = [(template, render_report(run, host, template)) for template in templates]
    extension = rendered[0][1][1]
    if extension == "html":
        import re
        sections = []
        for _, (_, _, content) in rendered:
            body = re.search(r"<body[^>]*>(.*)</body>", str(content), re.DOTALL | re.IGNORECASE)
            sections.append(body.group(1) if body else str(content))
        content = "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><title>压力测试组合报告</title><style>body{font-family:Arial,'Microsoft YaHei',sans-serif;margin:32px}section{margin-bottom:48px;border-bottom:2px solid #1677ff}table{border-collapse:collapse;width:100%}th,td{border:1px solid #ddd;padding:8px;text-align:left}pre{background:#1e1e1e;color:#eee;padding:16px;overflow:auto}</style></head><body>" + "<section>" + "</section><section>".join(sections) + "</section></body></html>"
        return "text/html; charset=utf-8", "html", content
    if extension == "xlsx":
        from copy import copy
        from openpyxl import Workbook, load_workbook
        combined = Workbook()
        combined.remove(combined.active)
        for template, (_, _, content) in rendered:
            workbook = load_workbook(io.BytesIO(content))
            for source in workbook.worksheets:
                target = combined.create_sheet(source.title[:31])
                for row in source.iter_rows():
                    for cell in row:
                        target.cell(cell.row, cell.column, cell.value)
                for chart in source._charts:
                    target.add_chart(copy(chart))
        output = io.BytesIO()
        combined.save(output)
        return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx", output.getvalue()
    if extension == "json":
        return "application/json; charset=utf-8", "json", json.dumps({"reports": [json.loads(content) for _, (_, _, content) in rendered]}, ensure_ascii=False, indent=2)
    return rendered[0][1][0], extension, "\n\n---\n\n".join(str(content) for _, (_, _, content) in rendered)
