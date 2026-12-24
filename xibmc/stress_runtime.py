"""统一压力测试运行时：主机档案、多类型并发、工具安装与实时指标。"""

from __future__ import annotations

import asyncio
import json
import glob
import os
import re
import shlex
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from . import operation_logs, storage, storage_test, stress_hosts, stress_result_templates, stress_sources, stress_tasks, stress_tools
from .stress import StressParams, _run_local_cpu, _run_local_gpu, _run_local_memory
from .stress_workers import GPU_WORKER, METRICS_WORKER, STRESS_WORKER

CPU_KINDS = ("cpu", "x86cpu", "armcpu")
VALID_KINDS = (*CPU_KINDS, "memory", "disk", "gpu", "nvidia_gpu", "ascend_gpu")


def is_gpu_kind(kind: str) -> bool:
    return kind in {"gpu", "nvidia_gpu", "ascend_gpu"}
TOOL_LABELS = {"auto": "自动选择", "stress-ng": "stress-ng", "memory-stress-ng": "stress-ng（内存）", "memory-stress-ng-floor": "stress-ng（内存保留 6GB）", "gpu_burn": "gpu_burn", "cuda-driver": "CUDA Driver API", "musa-stress": "MUSA / MTT S3000"}
_LAST_DISK_IO: tuple[float, int, int] | None = None


def tool_binary_name(tool: dict[str, Any]) -> str:
    lowered = str(tool.get("name") or "").lower()
    source = stress_sources.get_source(tool.get("source_id") or "") if tool.get("source_id") else None
    lowered = " ".join((lowered, str((source or {}).get("name") or "").lower()))
    if "stress-ng" in lowered:
        return "stress-ng"
    if "gpu-burn" in lowered or "gpu_burn" in lowered:
        return "gpu_burn"
    if "fio" in lowered:
        return "fio"
    return str(tool.get("id") or "stress-tool")


def tool_installed_path(tool: dict[str, Any]) -> str:
    return f"/usr/local/bin/{tool_binary_name(tool)}"


def tool_deployment_paths(tool: dict[str, Any], installed_by_kind: dict[str, Any]) -> list[str]:
    tool_id = tool["id"]
    source_id = tool.get("source_id") or ""
    legacy_path = f"/tmp/xibmc-stress-tools/custom_{tool_id}"
    remote_path = f"{legacy_path}_{source_id}" if source_id else legacy_path
    paths = {tool_installed_path(tool), remote_path}
    for kind in tool.get("kinds") or []:
        deployed = installed_by_kind.get(kind) or {}
        deployed_tool = deployed.get("custom_tool") or {}
        if deployed_tool.get("id") != tool_id or (source_id and deployed_tool.get("source_id") != source_id):
            continue
        for path in (deployed.get("custom_path"), deployed.get("installed_path")):
            wrong_binary = path.startswith("/usr/local/bin/") and os.path.basename(path) != tool_binary_name(tool)
            if path and not (source_id and path == legacy_path) and not wrong_binary:
                paths.add(path)
    return [tool_installed_path(tool), *sorted(paths - {tool_installed_path(tool)})]


def execute_tool_script(
    transport: Any,
    script: str,
    timeout: int,
    log: Any = None,
    **values: Any,
) -> Any:
    command = str(script or "").strip()
    if not command:
        return None
    for key, value in values.items():
        command = command.replace("{" + key + "}", str(value))
    runner = getattr(transport, "run_stream", None)
    if callable(runner):
        result, streamed = runner(command, timeout=timeout, on_output=log or (lambda text: None)), True
    else:
        result, streamed = transport.run(command, timeout=timeout), False
    if log and not streamed:
        for line in (result.stdout or "").splitlines()[-40:]:
            log(line)
        for line in (result.stderr or "").splitlines()[-40:]:
            log(line)
    return result


INSTALL_STEPS = (
    ("connect", "连接目标主机"),
    ("environment", "检测运行环境"),
    ("dependencies", "安装基础依赖"),
    ("workers", "部署压测脚本"),
    ("source_prepare", "准备源码工具"),
    ("source_upload", "上传源码工具"),
    ("compile", "编译源码工具"),
    ("install_script", "执行安装脚本"),
    ("publish", "发布工具命令"),
    ("custom_tools", "安装关联工具"),
    ("verify", "校验安装结果"),
)


def normalize_request(payload: dict[str, Any]) -> StressParams:
    params = StressParams(**{key: value for key, value in payload.items() if key in StressParams.__dataclass_fields__})
    try:
        from . import stress_tools
        parameter = stress_tools.get_tool(str(payload.get("tool") or "")) or {}
    except Exception:
        parameter = {}
    params.cpu_duration_min = int(payload.get("cpu_duration_min") or parameter.get("cpu_duration_min") or params.cpu_duration_min)
    params.memory_duration_min = int(payload.get("memory_duration_min") or parameter.get("memory_duration_min") or params.memory_duration_min)
    kinds = payload.get("kinds") or []
    if isinstance(kinds, str):
        kinds = [kinds]
    kinds = [kind for kind in kinds if kind in VALID_KINDS]
    if not kinds and payload.get("kind") in VALID_KINDS:
        kinds = [payload["kind"]]
    params.kind = kinds[0] if len(kinds) == 1 else "all"
    params.cpu_percent = max(1, min(99, int(payload.get("cpu_percent") or payload.get("percent") or 99)))
    params.mem_percent = max(1, min(99, int(payload.get("mem_percent") or payload.get("percent") or 90)))
    params.duration_min = max(1, min(10080, int(payload.get("duration_min") or 10)))
    params = params.normalized()
    params.kind = kinds[0] if len(kinds) == 1 else "all"
    if any(kind in CPU_KINDS for kind in kinds):
        params.duration_min = max(params.duration_min, params.cpu_duration_min)
    if "memory" in kinds:
        params.duration_min = max(params.duration_min, params.memory_duration_min)
    if "disk" in kinds and (params.disk_options or {}).get("benchmark_mode") == "as_ssd":
        expected = storage_test.suite_duration_sec(params.duration_min * 60, params.disk_options)
        params.duration_min = max(params.duration_min, (expected + 59) // 60)
    return params


def selected_kinds(params: StressParams, payload: dict[str, Any] | None = None) -> list[str]:
    kinds = (payload or {}).get("kinds") or []
    if isinstance(kinds, str):
        kinds = [kinds]
    selected = [kind for kind in kinds if kind in VALID_KINDS]
    return selected or (["x86cpu", "armcpu", "memory", "nvidia_gpu"] if params.kind == "all" else [params.kind])


def parameter_summary(params: StressParams, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    kinds = selected_kinds(params, payload)
    tool = (payload or {}).get("tool") or "auto"
    duration_sec = params.duration_min * 60
    if "disk" in kinds and (params.disk_options or {}).get("benchmark_mode") == "as_ssd":
        duration_sec = storage_test.suite_duration_sec(duration_sec, params.disk_options)
    summary: dict[str, Any] = {
        "duration_sec": duration_sec,
        "kinds": kinds,
        "cpu": {"percent": params.cpu_percent, "workers": params.workers or "auto", "method": params.cpu_method, "tool": "stress-ng"},
        "x86cpu": {"percent": params.cpu_percent, "workers": params.workers or "auto", "method": params.cpu_method, "tool": "stress-ng"},
        "armcpu": {"percent": params.cpu_percent, "workers": params.workers or "auto", "method": params.cpu_method, "tool": "stress-ng"},
        "memory": {"percent": params.mem_percent, "size_mb": params.mem_mb or "auto", "tool": "stress-ng"},
        "disk": {**(params.disk_options or (payload or {}).get("disk_options") or {}), "tool": (payload or {}).get("tool") or "stress-ng"},
        "gpu": {"memory_percent": params.mem_percent, "index": params.gpu_index or "all", "tool": tool, "exe_path": params.exe_path or "auto"},
        "nvidia_gpu": {"memory_percent": params.mem_percent, "index": params.gpu_index or "all", "tool": tool, "exe_path": params.exe_path or "auto"},
        "ascend_gpu": {"memory_percent": params.mem_percent, "index": params.gpu_index or "all", "tool": tool, "exe_path": params.exe_path or "auto"},
    }
    return {key: value for key, value in summary.items() if key in kinds or key in ("duration_sec", "kinds")}


def _disk_duration_sec(params: StressParams) -> int:
    duration = params.duration_min * 60
    if (params.disk_options or {}).get("benchmark_mode") == "as_ssd":
        return storage_test.suite_duration_sec(duration, params.disk_options)
    return duration


def local_metrics() -> dict[str, Any]:
    global _LAST_DISK_IO
    try:
        import psutil
        memory = psutil.virtual_memory()
        disk = psutil.disk_io_counters()
        now = time.time()
        read_bytes = int(disk.read_bytes) if disk else 0
        write_bytes = int(disk.write_bytes) if disk else 0
        read_speed = write_speed = 0.0
        if _LAST_DISK_IO:
            elapsed = max(0.001, now - _LAST_DISK_IO[0])
            read_speed = max(0, (read_bytes - _LAST_DISK_IO[1]) / elapsed)
            write_speed = max(0, (write_bytes - _LAST_DISK_IO[2]) / elapsed)
        _LAST_DISK_IO = (now, read_bytes, write_bytes)
        result = {
            "timestamp": time.time(),
            "cpu_percent": psutil.cpu_percent(interval=0.1),
            "memory_total_bytes": memory.total,
            "memory_used_bytes": memory.used,
            "memory_available_bytes": memory.available,
            "gpus": [],
            "disk_read_bytes_sec": round(read_speed, 2),
            "disk_write_bytes_sec": round(write_speed, 2),
        }
        gpus: list[dict[str, Any]] = []
        nvidia = shutil.which("nvidia-smi")
        if nvidia:
            try:
                output = subprocess.check_output([nvidia, "--query-gpu=index,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw", "--format=csv,noheader,nounits"], timeout=3, text=True)
                for line in output.splitlines():
                    parts = [part.strip() for part in line.split(",")]
                    if len(parts) >= 5:
                        gpus.append({"index": int(parts[0]), "utilization": float(parts[1]), "memory_used_mb": float(parts[2]), "memory_total_mb": float(parts[3]), "temperature_c": float(parts[4]), "power_draw_w": float(parts[5]) if len(parts) > 5 and parts[5] else 0})
            except Exception:
                pass
        if not gpus and shutil.which("ixsmi"):
            try:
                output = subprocess.check_output(["ixsmi"], timeout=3, text=True, stderr=subprocess.STDOUT)
                pattern = r"\|\s*(\d+)\s+Iluvatar[^\n]*\n\|[^|]*?(\d+)C[^|]*\|\s*(\d+)MiB / (\d+)MiB\s*\|\s*(\d+)%"
                for index, temperature, used, total, utilization in re.findall(pattern, output):
                    gpus.append({"index": int(index), "utilization": float(utilization), "memory_used_mb": float(used), "memory_total_mb": float(total), "temperature_c": float(temperature)})
            except Exception:
                pass
        result["gpus"] = gpus
        return result
    except Exception:
        return {"timestamp": time.time(), "cpu_percent": 0, "memory_total_bytes": 0, "memory_used_bytes": 0, "memory_available_bytes": 0, "gpus": [], "disk_read_bytes_sec": 0, "disk_write_bytes_sec": 0}


def _remote_metrics(transport: Any) -> dict[str, Any]:
    result = transport.run("python3 /tmp/xibmc-stress-tools/stress_metrics.py", timeout=15)
    if result.exit_code != 0:
        raise RuntimeError(result.stderr or "资源采样脚本执行失败")
    return json.loads(result.stdout.strip().splitlines()[-1])


def ensure_linux_tools(transport: Any, log: Any = None, on_step: Any = None) -> dict[str, Any]:
    def emit(text: str) -> None:
        if log:
            log(text)

    def step(key: str, status: str) -> None:
        if on_step:
            on_step(key, status)

    step("environment", "running")
    emit("检查 stress-ng 与 Python 3 运行环境")
    commands: list[str] = []
    if transport.run("command -v stress-ng", timeout=15).exit_code != 0:
        commands.append(
            "if command -v apt-get >/dev/null; then apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y stress-ng python3; "
            "elif command -v dnf >/dev/null; then dnf install -y stress-ng python3; "
            "elif command -v yum >/dev/null; then yum install -y stress-ng python3; else exit 3; fi"
        )
    if transport.run("command -v python3", timeout=15).exit_code != 0:
        commands.append(
            "if command -v apt-get >/dev/null; then apt-get update && apt-get install -y python3; "
            "elif command -v dnf >/dev/null; then dnf install -y python3; else exit 4; fi"
        )
    privileged = transport.run("id -u", timeout=15).stdout.strip() != "0"
    install_errors: list[str] = []
    step("environment", "done")
    step("dependencies", "running")
    for command in commands:
        emit("正在通过系统包管理器安装压力测试工具")
        result = transport.run_privileged(command, timeout=900) if privileged else transport.run(command, timeout=900)
        if result.exit_code != 0:
            install_errors.append(result.stderr or result.stdout or "包管理器安装失败")
            continue
        for line in (result.stdout or "").splitlines()[-20:]:
            emit(line)
    step("dependencies", "done")
    step("workers", "running")
    emit("部署 GPU 压测与资源采样脚本")
    directory = transport.run("mkdir -p /tmp/xibmc-stress-tools", timeout=30)
    if directory.exit_code != 0:
        raise RuntimeError(f"创建压测脚本目录失败：{directory.stderr or directory.stdout}")
    transport.put_text("/tmp/xibmc-stress-tools/stress_worker.py", STRESS_WORKER)
    transport.put_text("/tmp/xibmc-stress-tools/gpu_stress_worker.py", GPU_WORKER)
    transport.put_text("/tmp/xibmc-stress-tools/stress_metrics.py", METRICS_WORKER)
    cuda = transport.run("find /usr/local -path '*/lib64/libcuda.so.1' -print -quit 2>/dev/null", timeout=20).stdout.strip()
    gpu_burn = transport.run("command -v gpu_burn || test -x ./gpu_burn", timeout=15).exit_code == 0
    musa_stress = transport.run("command -v musa-stress", timeout=15).exit_code == 0
    stress_ng = transport.run("command -v stress-ng", timeout=15).exit_code == 0
    python3 = transport.run("command -v python3", timeout=15).exit_code == 0
    if not python3:
        detail = f"：{install_errors[-1]}" if install_errors else ""
        raise RuntimeError(f"压力测试工具安装失败：系统缺少 Python 3，且无法通过包管理器安装{detail}")
    if not stress_ng:
        if install_errors:
            emit("系统仓库未提供 stress-ng，Python 备用引擎已就绪，继续尝试源码编译安装")
        else:
            emit("未检测到 stress-ng，已启用 Python 备用 CPU/内存压测引擎")
    step("workers", "done")
    return {
        "stress_ng": stress_ng,
        "python3": python3,
        "python_stress": True,
        "cuda_driver": bool(cuda),
        "cuda_library": cuda,
        "gpu_burn": gpu_burn,
        "musa_stress": musa_stress,
        "metrics_worker": "/tmp/xibmc-stress-tools/stress_metrics.py",
        "installed_at": time.time(),
    }


def login_host(host_id: str) -> dict[str, Any]:
    from .logpull.transports import SshTransport, WinrmTransport

    host = stress_hosts.get_host(host_id)
    if not host:
        raise KeyError("主机不存在")
    stress_hosts.update_status(host_id, "connecting", "正在连接并安装压力测试工具")
    transport = None
    logs: list[str] = []
    try:
        if host.get("transport") == "winrm":
            transport = WinrmTransport(host["host"], host.get("port") or 5985, host["username"], host["password"], timeout=60)
        else:
            transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
        transport.connect()
        detected = apply_detected_system(host, transport)
        logs.append(f"SSH/WinRM 连接成功：{host['host']}")
        logs.append(f"识别系统：{detected['name']} {detected['version']}".strip())
        tools = ensure_linux_tools(transport, logs.append) if transport.os_family != "windows" else {"windows_builtin": True, "installed_at": time.time()}
        logs.append("压力测试工具安装完成")
        stress_hosts.update_status(host_id, "connected", "登录成功，压力测试工具已就绪", tools)
        return {"ok": True, "os_family": transport.os_family, "tools": tools, "logs": logs, "host": stress_hosts.list_hosts()}
    except Exception as exc:
        stress_hosts.update_status(host_id, "disconnected", str(exc))
        raise
    finally:
        if transport:
            transport.close()


def disconnect_host(host_id: str) -> dict[str, Any]:
    if not stress_hosts.get_host(host_id):
        raise KeyError("主机不存在")
    stress_hosts.update_status(host_id, "disconnected", "已断开连接")
    return {"ok": True}


def require_host_connection(host_id: str) -> None:
    host = stress_hosts.get_host(host_id)
    if not host:
        raise KeyError("主机不存在")
    if host.get("connection_status") != "connected":
        protocol = "WinRM" if host.get("transport") == "winrm" else "SSH"
        raise ValueError(f"{protocol} 服务器无法连接")


def test_host_connection(host_id: str, record_log: bool = True) -> dict[str, Any]:
    from .logpull.transports import SshTransport, WinrmTransport

    host = stress_hosts.get_host(host_id)
    if not host:
        raise KeyError("主机不存在")
    stress_hosts.update_status(host_id, "connecting", "正在测试 SSH / WinRM 连接")
    transport = None
    try:
        if host.get("transport") == "winrm":
            transport = WinrmTransport(host["host"], host.get("port") or 5985, host["username"], host["password"], timeout=30)
        else:
            transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
        transport.connect()
        result = transport.run("echo xibmc-connection-ok", timeout=15)
        if result.exit_code != 0:
            raise RuntimeError(result.stderr or result.stdout or "连接测试命令执行失败")
        detected = apply_detected_system(host, transport)
        protocol = "WinRM" if host.get("transport") == "winrm" else "SSH"
        message = f"{protocol} 连接成功 · {detected['name']} {detected['version']}".strip()
        stress_hosts.update_status(host_id, "connected", message)
        if record_log:
            operation_logs.record("CHECK", f"host:{host_id}", 200, 0, message)
        return {"ok": True, "protocol": protocol, "system": detected, "host": stress_hosts.list_hosts()}
    except Exception as exc:
        stress_hosts.update_status(host_id, "disconnected", str(exc))
        if record_log:
            operation_logs.record("CHECK", f"host:{host_id}", 500, 0, str(exc))
        raise
    finally:
        if transport:
            transport.close()


def kind_duration_min(params: StressParams, kind: str) -> int:
    return params.cpu_duration_min if kind in CPU_KINDS else params.memory_duration_min if kind == "memory" else params.duration_min


def linux_command(params: StressParams, kind: str, tools: dict[str, Any], payload: dict[str, Any]) -> str:
    duration = kind_duration_min(params, kind) * 60
    workers = params.workers or "$(nproc)"
    tool = tools.get("effective_tool") or payload.get("tool") or "auto"
    custom_kind = (tools.get("custom_by_kind") or {}).get(kind)
    if custom_kind:
        return stress_tools.command_for(custom_kind["custom_tool"], custom_kind["custom_path"], duration, kind, params)
    if tools.get("custom_command"):
        return stress_tools.command_for(tools["custom_tool"], tools["custom_path"], duration, kind, params)
    if kind in CPU_KINDS:
        if tools.get("stress_ng") is False:
            return f"python3 /tmp/xibmc-stress-tools/stress_worker.py --kind cpu --seconds {duration} --percent {params.cpu_percent} --workers {params.workers}"
        return f"stress-ng --cpu {workers} --cpu-load {params.cpu_percent} --cpu-method {params.cpu_method} --timeout {duration}s --metrics-brief --nice 19"
    if kind == "memory":
        if tools.get("stress_ng") is False:
            return f"python3 /tmp/xibmc-stress-tools/stress_worker.py --kind memory --seconds {duration} --percent {params.mem_percent}"
        if tool == "memory-stress-ng-floor":
            return (
                "mem_kb=$(awk '/MemTotal/ {print $2}' /proc/meminfo); "
                f"use_kb=$((mem_kb*{params.mem_percent}/100)); left_kb=$((mem_kb-use_kb)); "
                "[ $left_kb -lt 6291456 ] && use_kb=$((mem_kb-6291456)); "
                f"stress-ng --vm 16 --vm-bytes $((use_kb/16))K --vm-keep --timeout {duration}s --metrics-brief --nice 19"
            )
        size = f"{params.mem_mb}M" if params.mem_mb else f"{params.mem_percent}%"
        return f"stress-ng --vm 1 --vm-bytes {size} --vm-method write --timeout {duration}s --metrics-brief --nice 19"
    if kind == "disk":
        if tools.get("stress_ng") is False:
            raise ValueError("硬盘压测需要 stress-ng，当前仅安装了 Python 备用引擎")
        return f"stress-ng --hdd 1 --hdd-bytes 1G --timeout {duration}s --metrics-brief --nice 19"
    if tool == "stress-ng":
        raise ValueError("stress-ng 不支持 GPU 压测，请选择 auto、cuda-driver 或 gpu_burn")
    if tool == "gpu_burn" or (tool == "auto" and not tools.get("cuda_driver")):
        exe = params.exe_path or ("./gpu_burn" if tools.get("gpu_burn") else "gpu_burn")
        return f"{shlex.quote(exe)} -d {duration}"
    if tool == "musa-stress":
        return f"musa-stress -d {duration}"
    env = f"LD_LIBRARY_PATH={shlex.quote(os.path.dirname(tools.get('cuda_library') or ''))} " if tools.get("cuda_library") else ""
    return f"{env}python3 /tmp/xibmc-stress-tools/gpu_stress_worker.py --seconds {duration} --memory-percent {params.mem_percent} --gpu-index {params.gpu_index}"


def cleanup_host_run(host_id: str, run_id: str) -> dict[str, Any]:
    from .logpull.transports import SshTransport

    host = stress_hosts.get_host(host_id)
    if not host:
        raise KeyError("主机不存在")
    if host.get("transport") == "winrm":
        raise RuntimeError("WinRM 残留任务清理暂不支持，请在目标主机结束对应压测进程")
    transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
    transport.connect()
    try:
        pattern = f"[x]ibmc-stress-{run_id}"
        terminate = (
            f"for pgid in $(ps -eo pgid=,args= | awk '/{pattern}/ {{print $1}}' | sort -u); do "
            f"kill -TERM -- -$pgid 2>/dev/null || true; done; sleep 1; "
            f"for pgid in $(ps -eo pgid=,args= | awk '/{pattern}/ {{print $1}}' | sort -u); do "
            f"kill -KILL -- -$pgid 2>/dev/null || true; done"
        )
        result = transport.run_privileged(terminate, timeout=30)
        if result.exit_code != 0:
            raise RuntimeError(result.stderr or result.stdout or "远端进程清理失败")
        stress_hosts.update_task_status(host_id, "已停止")
        operation_logs.record("RUN", f"run:{run_id}", 200, 0, "远端残留压力测试进程已清理")
        return {"ok": True, "run_id": run_id}
    finally:
        transport.close()


def get_host_metrics(host_id: str) -> dict[str, Any]:
    from .logpull.transports import SshTransport

    host = stress_hosts.get_host(host_id)
    if not host:
        raise KeyError("主机不存在")
    if host.get("transport") == "winrm":
        raise RuntimeError("WinRM 主机暂不支持实时资源监控")
    transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
    transport.connect()
    try:
        transport.run("mkdir -p /tmp/xibmc-stress-tools", timeout=30)
        transport.put_text("/tmp/xibmc-stress-tools/stress_metrics.py", METRICS_WORKER)
        return _remote_metrics(transport)
    finally:
        transport.close()


async def scan_stress_hosts(targets: list[dict[str, Any]], ports: list[int] | None = None, timeout: float = 1.0) -> list[dict[str, Any]]:
    from .discovery.scanner import expand_batch

    probe_ports = sorted({int(port) for port in (ports or [22, 5985]) if 1 <= int(port) <= 65535})
    if not probe_ports:
        raise ValueError("请至少配置一个有效扫描端口")
    hosts = expand_batch(targets)
    semaphore = asyncio.Semaphore(64)

    async def probe_port(host: str, port: int) -> bool:
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
        except Exception:
            return False
        try:
            if port == 22:
                return (await asyncio.wait_for(reader.read(256), timeout=max(timeout, 2))).startswith(b"SSH-")
            if port not in (5985, 5986):
                try:
                    banner = await asyncio.wait_for(reader.read(256), timeout=max(timeout, 2))
                    if banner.startswith(b"SSH-"):
                        return True
                except Exception:
                    pass
            request = f"GET /wsman HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode()
            writer.write(request)
            await writer.drain()
            response = await asyncio.wait_for(reader.read(512), timeout=max(timeout, 2))
            return response.startswith(b"HTTP/")
        except Exception:
            return False
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def probe(host: str) -> dict[str, Any]:
        async with semaphore:
            opened = []
            for port in probe_ports:
                if await probe_port(host, port):
                    opened.append(port)
            if not opened:
                return {"host": host, "open_ports": []}
            port = 22 if 22 in opened else 5985 if 5985 in opened else opened[0]
            return {
                "host": host,
                "open_ports": opened,
                "transport": "winrm" if port == 5985 else "ssh",
                "port": port,
            }

    return [item for item in await asyncio.gather(*(probe(host) for host in hosts)) if item["open_ports"]]


def _normalize_arch(value: str) -> str:
    arch = str(value or "").strip().splitlines()[0].strip().lower() if str(value or "").strip() else ""
    return {
        "amd64": "x86_64",
        "x64": "x86_64",
        "arm64": "aarch64",
        "i386": "x86",
        "i686": "x86",
    }.get(arch, arch)


def _detect_remote_arch(transport: Any) -> str:
    command = "$env:PROCESSOR_ARCHITECTURE" if transport.os_family == "windows" else "uname -m"
    try:
        result = transport.run(command, timeout=15)
        if result.exit_code == 0:
            return _normalize_arch(result.stdout)
    except Exception:
        pass
    return ""


def detect_remote_system(transport: Any) -> dict[str, str]:
    arch = _detect_remote_arch(transport)
    if transport.os_family == "windows":
        result = transport.run("cmd /c ver", timeout=15)
        text = f"{result.stdout}\n{result.stderr}".strip()
        version = ""
        match = re.search(r"(?:Version|版本)\s*([0-9]+\.[0-9]+\.[0-9]+)", text, re.IGNORECASE)
        if match:
            version = match.group(1)
        return {"system_type": "windows", "distro": "windows", "version": version, "name": text or "Windows", "arch": arch}
    result = transport.run("cat /etc/os-release", timeout=15)
    values: dict[str, str] = {}
    for line in (result.stdout or "").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    distro = values.get("ID") or values.get("NAME") or "linux"
    version = values.get("VERSION_ID") or values.get("VERSION") or ""
    name = values.get("PRETTY_NAME") or values.get("NAME") or distro
    return {"system_type": "linux", "distro": distro, "version": version, "name": name, "arch": arch}


def apply_detected_system(host: dict[str, Any], transport: Any) -> dict[str, str]:
    detected = detect_remote_system(transport)
    payload = dict(host)
    payload["system_type"] = detected["system_type"]
    payload["os"] = detected["system_type"]
    payload["detected_system"] = detected["name"]
    payload["detected_distro"] = detected["distro"]
    payload["os_version"] = detected["version"]
    payload["arch"] = detected.get("arch") or host.get("arch") or ""
    if str(host.get("distro") or "").lower() in ("", "generic", "adaptive"):
        payload["distro"] = detected["distro"]
    stress_hosts.save_host(payload, host["id"], preserve_status=True)
    return detected


@dataclass
class RuntimeRun:
    id: str
    params: StressParams
    payload: dict[str, Any]
    host_id: str = ""
    hostname: str = ""
    status: str = "pending"
    command: str = ""
    logs: list[str] = field(default_factory=list)
    metrics: list[dict[str, Any]] = field(default_factory=list)
    result: dict[str, Any] = field(default_factory=dict)
    progress: int = 0
    steps: list[dict[str, Any]] = field(default_factory=list)
    current_step: str = ""
    started_at: float = 0.0
    finished_at: float = 0.0
    stop_event: threading.Event = field(default_factory=threading.Event)
    stop_requested_at: float = 0.0
    stop_reason: str = ""
    last_persist: float = 0.0
    thread: threading.Thread | None = None

    def summary(self) -> dict[str, Any]:
        templates = stress_result_templates.resolve_run_templates(self, selected_kinds(self.params, self.payload))
        template = templates[0] if templates else None
        return {
            "id": self.id, "host_id": self.host_id, "hostname": self.hostname,
            "mode": self.params.mode, "os": self.params.os, "kind": self.params.kind,
            "kinds": selected_kinds(self.params, self.payload), "host": self.params.host,
            "duration_min": self.params.duration_min, "status": self.status,
            "progress": self.progress, "steps": self.steps, "current_step": self.current_step,
            "command": self.command, "started_at": self.started_at,
            "finished_at": self.finished_at, "result": self.result,
            "metrics": self.metrics[-120:] if self.metrics else [], "log_count": len(self.logs),
            "tool": self.payload.get("tool") or "auto",
            "result_template_id": (template or {}).get("id") or "",
            "result_template_ids": [item.get("id") for item in templates],
            "result_template_format": (template or {}).get("format") or "",
            "params": {**self.params.__dict__, "password": ""},
            "parameter_summary": parameter_summary(self.params, self.payload),
            "stop_requested_at": self.stop_requested_at,
            "stop_reason": self.stop_reason,
            "elapsed_sec": round((self.finished_at or time.time()) - self.started_at, 3) if self.started_at else 0,
        }


class RuntimeManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._runs: dict[str, RuntimeRun] = {}
        self._order: list[str] = []
        self._restored = False

    def restore(self) -> None:
        if self._restored:
            return
        self._restored = True
        for item in reversed(storage.list_stress_runs(100)):
            params = StressParams(**item.get("params", {}))
            payload = dict(item.get("payload") or {})
            payload["password"] = ""
            status = item.get("status") or "failed"
            result = dict(item.get("result") or {})
            finished_at = float(item.get("finished_at") or 0)
            interrupted = status in ("pending", "running")
            if interrupted:
                status = "stopped"
                result.setdefault("error", "服务重启，未完成的任务已标记为停止")
                finished_at = time.time()
            run = RuntimeRun(
                id=item["id"], params=params, payload=payload,
                host_id=item.get("host_id") or "", hostname=item.get("hostname") or "",
                status=status, logs=list(item.get("logs") or []),
                metrics=list(item.get("metrics") or []), result=result,
                started_at=float(item.get("started_at") or 0), finished_at=finished_at,
                progress=int(item.get("progress") or (100 if status == "done" else 0)),
                steps=list(item.get("steps") or []), current_step=item.get("current_step") or "",
            )
            with self._lock:
                self._runs[run.id] = run
                self._order.append(run.id)
            if status == "stopped" and result.get("error"):
                self._persist(run)
            if interrupted and run.host_id:
                host = stress_hosts.get_host(run.host_id)
                if host and host.get("active_run_id") == run.id and host.get("task_status") == "运行中":
                    stress_hosts.update_task_status(run.host_id, "已停止")
                    threading.Thread(target=self._cleanup_restored_run, args=(run.host_id, run.id), daemon=True).start()
        for host in stress_hosts.list_hosts():
            run = self._runs.get(host.get("active_run_id") or "")
            if host.get("task_status") == "运行中" and run and run.status not in ("pending", "running"):
                stress_hosts.update_task_status(host["id"], "已停止")
                threading.Thread(target=self._cleanup_restored_run, args=(host["id"], run.id), daemon=True).start()

    def _cleanup_restored_run(self, host_id: str, run_id: str) -> None:
        try:
            cleanup_host_run(host_id, run_id)
        except Exception as exc:
            operation_logs.record("RUN", f"run:{run_id}", 500, 0, f"重启后远端清理失败：{exc}")

    def _persist(self, run: RuntimeRun) -> None:
        params = {**run.params.__dict__, "password": ""}
        payload = {**run.payload, "password": ""}
        storage.save_stress_run({
            "id": run.id, "host_id": run.host_id, "hostname": run.hostname,
            "status": run.status, "params": params, "payload": payload,
            "logs": run.logs, "metrics": run.metrics, "result": run.result,
            "started_at": run.started_at, "finished_at": run.finished_at,
            "progress": run.progress, "steps": run.steps, "current_step": run.current_step,
        })
        run.last_persist = time.time()

    def start(self, payload: dict[str, Any]) -> str:
        params = normalize_request(payload)
        if any(is_gpu_kind(kind) for kind in selected_kinds(params, payload)) and payload.get("tool") == "stress-ng":
            raise ValueError("stress-ng 不支持 GPU 压测，请选择 auto、cuda-driver 或 gpu_burn")
        host_id = str(payload.get("host_id") or "")
        hostname = "客户端（本机）"
        if params.mode == "remote":
            host = stress_hosts.get_host(host_id) if host_id else None
            if host:
                params.host, params.port, params.username, params.password = host["host"], host.get("port") or 0, host["username"], host["password"]
                params.os = host.get("os") or params.os
                hostname = host.get("name") or host["host"]
            elif params.host:
                hostname = params.host
            else:
                raise ValueError("远程测试必须选择已保存的主机")
        run = RuntimeRun(uuid.uuid4().hex[:12], params, dict(payload), host_id, hostname)
        with self._lock:
            if host_id and any(
                item.host_id == host_id and item.status in ("pending", "running")
                for item in self._runs.values()
            ):
                raise ValueError("该主机已有压力测试任务正在运行，请先停止当前任务")
            self._runs[run.id] = run
            self._order.append(run.id)
            if len(self._order) > 100:
                self._runs.pop(self._order.pop(0), None)
        if payload.get("task_id"):
            stress_tasks.update_run(payload["task_id"], run.id, "running")
        if run.host_id:
            stress_hosts.update_task_status(run.host_id, "运行中", run.id)
        run.thread = threading.Thread(target=self._execute, args=(run,), daemon=True)
        run.thread.start()
        return run.id

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return [self._runs[item].summary() for item in reversed(self._order[-limit:])]

    def get(self, run_id: str) -> RuntimeRun | None:
        return self._runs.get(run_id)

    def stop(self, run_id: str) -> bool:
        run = self._runs.get(run_id)
        if not run or run.status not in ("pending", "running"):
            return False
        if not run.stop_event.is_set():
            run.stop_requested_at = time.time()
            run.stop_reason = "用户手动停止"
            self._log(run, "收到停止请求，正在终止压力测试进程")
        run.stop_event.set()
        thread = run.thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=20)
            if thread.is_alive():
                self._log(run, "停止请求已发送，远程进程清理仍在进行")
            else:
                self._persist(run)
        return True

    def _build_run_steps(self, run: RuntimeRun) -> list[dict[str, Any]]:
        labels = {
            "cpu": "CPU 测试", "x86cpu": "x86 CPU 测试", "armcpu": "ARM CPU 测试",
            "memory": "内存测试", "gpu": "GPU 测试", "disk": "存储测试",
        }
        steps: list[dict[str, Any]] = []
        for kind in selected_kinds(run.params, run.payload):
            options = storage_test.normalize_options(run.params.disk_options)
            if kind == "disk" and options.get("benchmark_mode") == "as_ssd" and options.get("as_ssd_tests"):
                configs = options.get("as_ssd_test_configs") or {}
                for name in options["as_ssd_tests"]:
                    steps.append({
                        "key": f"disk:{name}", "kind": kind,
                        "label": (configs.get(name) or {}).get("label") or name,
                        "status": "pending",
                    })
            else:
                steps.append({"key": kind, "kind": kind, "label": labels.get(kind, kind), "status": "pending"})
        return steps

    def _update_run_progress(self, run: RuntimeRun, log_transitions: bool = False) -> None:
        if not run.steps:
            return
        now = time.time()
        if run.status == "done":
            run.progress = 100
            for step in run.steps:
                step["status"] = "done"
            run.current_step = ""
            return
        total = max(1, run.params.duration_min * 60)
        kinds = selected_kinds(run.params, run.payload)
        if kinds == ["disk"] and (run.params.disk_options or {}).get("benchmark_mode") == "as_ssd":
            total = max(total, storage_test.suite_duration_sec(total, run.params.disk_options))
        elapsed = max(0, now - run.started_at) if run.started_at else 0
        ratio = min(1, elapsed / total)
        run.progress = min(99, int(ratio * 100)) if run.status == "running" else run.progress
        disk_steps = [step for step in run.steps if step.get("kind") == "disk"]
        if len(disk_steps) > 1 and run.status == "running":
            completed = min(len(disk_steps), int(ratio * len(disk_steps)))
            for index, step in enumerate(disk_steps):
                if index < completed:
                    step["status"] = "done"
                elif index == completed:
                    step["status"] = "running"
                else:
                    step["status"] = "pending"
        else:
            current = next((step for step in run.steps if step.get("status") == "running"), None)
            if current is None and run.status == "running":
                current = next((step for step in run.steps if step.get("status") == "pending"), None)
                if current:
                    current["status"] = "running"
        if run.status == "failed":
            for step in run.steps:
                if step.get("status") == "running":
                    step["status"] = "failed"
        elif run.status == "stopped":
            for step in run.steps:
                if step.get("status") in {"pending", "running"}:
                    step["status"] = "stopped"
        current = next((step for step in run.steps if step.get("status") == "running"), None)
        run.current_step = (current or {}).get("label") or ""
        if log_transitions:
            status_labels = {"running": "进行中", "done": "已完成", "failed": "失败", "stopped": "已停止"}
            for step in run.steps:
                marker = status_labels.get(step.get("status") or "")
                if marker and not step.get("_logged_status"):
                    self._log(run, f"[{marker}] {step.get('label') or step.get('key')}")
                    step["_logged_status"] = step.get("status")

    def _complete_run_kind(self, run: RuntimeRun, kind: str) -> None:
        for step in run.steps:
            if step.get("kind") == kind:
                step["status"] = "done"
                self._log(run, f"[已完成] {step.get('label') or step.get('key')}")
                step["_logged_status"] = "done"
        self._update_run_progress(run)

    def _log(self, run: RuntimeRun, text: str) -> None:
        run.logs.append(f"[{time.strftime('%H:%M:%S')}] {text}")
        if len(run.logs) > 5000:
            del run.logs[:-4000]
        self._update_run_progress(run)
        if time.time() - run.last_persist >= 5:
            self._persist(run)

    def _execute(self, run: RuntimeRun) -> None:
        run.steps = self._build_run_steps(run)
        run.status, run.started_at = "running", time.time()
        self._log(run, "===== 测试菜单 =====")
        for step in run.steps:
            self._log(run, f"[待执行] {step.get('label') or step.get('key')}")
        self._persist(run)
        try:
            if run.params.mode == "local":
                self._run_local(run)
            elif run.params.os == "windows":
                self._run_windows(run)
            else:
                self._run_remote_linux(run)
            run.status = "stopped" if run.stop_event.is_set() else "done"
            if run.status == "done":
                run.progress = 100
            if run.status == "stopped":
                run.result.setdefault("stop", {
                    "requested_at": run.stop_requested_at,
                    "reason": run.stop_reason,
                    "finished_at": time.time(),
                })
        except Exception as exc:
            run.status = "failed"
            self._update_run_progress(run, log_transitions=True)
            if run.result.get("storage_report"):
                run.result["error"] = str(exc)
                run.result.setdefault("kinds", {})
            else:
                run.result = {"error": str(exc)}
            self._log(run, f"执行失败：{exc}")
        finally:
            run.finished_at = time.time()
            if run.payload.get("task_id"):
                stress_tasks.update_run(run.payload["task_id"], run.id, run.status)
            if run.host_id:
                status = {"done": "已完成", "stopped": "已停止", "failed": "已停止"}.get(run.status, "运行中")
                stress_hosts.update_task_status(run.host_id, status)
            operation_logs.record("RUN", f"run:{run.id}", 200 if run.status == "done" else 400, 0, f"压力测试任务结束：{run.status}")
            self._persist(run)
            self._log(run, f"运行结束：{run.status}")
            self._persist(run)

    def _run_local(self, run: RuntimeRun) -> None:
        results: dict[str, Any] = {}
        errors: list[str] = []

        def one(kind: str) -> None:
            try:
                self._log(run, f"启动 {kind.upper()} 压测")
                custom = stress_tools.get_tool_internal(run.payload.get("tool") or "")
                effective_tool = (custom or {}).get("builtin_tool") or run.payload.get("tool") or "auto"
                if custom:
                    results[kind] = self._run_local_custom(run, kind, custom)
                elif kind in CPU_KINDS:
                    from dataclasses import replace
                    results[kind] = _run_local_cpu(replace(run.params, duration_min=kind_duration_min(run.params, kind)), run)  # type: ignore[arg-type]
                elif kind == "memory":
                    from dataclasses import replace
                    results[kind] = _run_local_memory(replace(run.params, duration_min=kind_duration_min(run.params, kind)), run)  # type: ignore[arg-type]
                elif kind == "disk":
                    results[kind] = self._run_local_disk(run)
                else:
                    if effective_tool != "gpu_burn" and not run.params.exe_path:
                        results[kind] = self._run_local_gpu_driver(run)
                    else:
                        results[kind] = _run_local_gpu(run.params, run)  # type: ignore[arg-type]
                item = results[kind]
                if item.get("errors") or item.get("exit_code", 0) != 0:
                    raise RuntimeError(f"{kind.upper()} 压测返回错误：{item}")
                self._complete_run_kind(run, kind)
            except Exception as exc:
                errors.append(f"{kind}: {exc}")
                self._log(run, f"{kind.upper()} 压测失败：{exc}")

        sampler_stop = threading.Event()

        def sample() -> None:
            while not sampler_stop.wait(2):
                run.metrics.append(local_metrics())
                self._update_run_progress(run, log_transitions=True)
                if time.time() - run.last_persist >= 5:
                    self._persist(run)

        sampler = threading.Thread(target=sample, daemon=True)
        sampler.start()
        threads = [threading.Thread(target=one, args=(kind,)) for kind in selected_kinds(run.params, run.payload)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        sampler_stop.set()
        run.result = {"kinds": results, "errors": errors}
        disk_report = (results.get("disk") or {}).get("storage_report")
        if disk_report:
            run.result["storage_report"] = disk_report
        if errors:
            raise RuntimeError("；".join(errors))

    def _run_local_disk(self, run: RuntimeRun) -> dict[str, Any]:
        options = run.params.disk_options
        custom = stress_tools.get_tool_internal(run.payload.get("tool") or "")
        if custom:
            binary = custom.get("binary_path") or ""
            if not binary or not os.path.isfile(binary):
                raise RuntimeError(f"工具 {custom['name']} 未上传编译好的二进制，无法在本机执行")
            return self._run_local_custom(run, "disk", custom)
        binary = run.params.exe_path or shutil.which("fio") or shutil.which("stress-ng") or ""
        if not binary:
            raise RuntimeError("本机未找到 fio 或 stress-ng，请先安装存储测试工具")
        if "fio" in os.path.basename(binary).lower():
            if (options or {}).get("benchmark_mode") == "as_ssd":
                storage_test.ensure_ioengine(None, binary, options, lambda text: self._log(run, text))
            command = stress_tools.command_for({"name": "fio"}, binary, run.params.duration_min * 60, "disk", run.params)
        else:
            command = f"{shlex.quote(binary)} --hdd 1 --hdd-bytes 1G --timeout {run.params.duration_min * 60}s --metrics-brief"
        self._log(run, f"启动 DISK 工具：{command}")
        process = subprocess.Popen(command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        output: list[str] = []
        try:
            while True:
                line = process.stdout.readline() if process.stdout else ""
                if not line:
                    if process.poll() is not None:
                        break
                    time.sleep(0.1)
                    continue
                output.append(line.rstrip())
                self._log(run, line.rstrip())
                if run.stop_event.is_set():
                    process.terminate()
                    break
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except Exception:
                    process.kill()
        result = {"exit_code": process.returncode, "output": "\n".join(output)[-8000:], "options": options}
        report = storage_test.parse_report(result["output"], options, storage_test.collect_metadata(None, binary), _disk_duration_sec(run.params))
        report.pop("raw_fio", None)
        result["storage_report"] = report
        return result

    def _run_local_gpu_driver(self, run: RuntimeRun) -> dict[str, Any]:
        libraries = glob.glob("/usr/local/corex-*/lib64/libcuda.so.1")
        if not libraries:
            raise RuntimeError("本机未找到 CUDA Driver 库，请在工具中选择 gpu_burn 并指定路径")
        handle, path = tempfile.mkstemp(prefix="xibmc-gpu-stress-", suffix=".py")
        os.close(handle)
        try:
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(GPU_WORKER)
            env = dict(os.environ)
            env["LD_LIBRARY_PATH"] = os.path.dirname(libraries[0]) + os.pathsep + env.get("LD_LIBRARY_PATH", "")
            command = ["python3", path, "--seconds", str(run.params.duration_min * 60), "--memory-percent", str(run.params.mem_percent), "--gpu-index", str(run.params.gpu_index)]
            self._log(run, f"启动 CUDA Driver GPU 压测：{' '.join(command)}")
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", env=env)
            output: list[str] = []
            try:
                while True:
                    line = process.stdout.readline() if process.stdout else ""
                    if not line:
                        if process.poll() is not None:
                            break
                        time.sleep(0.1)
                        continue
                    output.append(line.rstrip())
                    self._log(run, line.rstrip())
                    if run.stop_event.is_set():
                        process.terminate()
                        break
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except Exception:
                        process.kill()
            return {"exit_code": process.returncode, "output": "\n".join(output)[-8000:], "tool": "cuda-driver"}
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _run_local_custom(self, run: RuntimeRun, kind: str, tool: dict[str, Any]) -> dict[str, Any]:
        binary = tool.get("binary_path") or ""
        if not binary or not os.path.isfile(binary):
            raise RuntimeError(f"工具 {tool['name']} 未上传编译好的二进制，无法在本机执行")
        command = stress_tools.command_for(tool, binary, kind_duration_min(run.params, kind) * 60, kind, run.params)
        if kind == "disk" and (run.params.disk_options or {}).get("benchmark_mode") == "as_ssd":
            storage_test.ensure_ioengine(None, binary, run.params.disk_options, lambda text: self._log(run, text))
            command = stress_tools.command_for(tool, binary, kind_duration_min(run.params, kind) * 60, kind, run.params)
        self._log(run, f"启动自定义 {kind.upper()} 工具：{command}")
        process = subprocess.Popen(command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        output: list[str] = []
        try:
            while True:
                line = process.stdout.readline() if process.stdout else ""
                if not line:
                    if process.poll() is not None:
                        break
                    time.sleep(0.1)
                    continue
                output.append(line.rstrip())
                self._log(run, line.rstrip())
                if run.stop_event.is_set():
                    process.terminate()
                    break
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except Exception:
                    process.kill()
        result = {"exit_code": process.returncode, "output": "\n".join(output)[-8000:], "tool": tool["name"]}
        if kind == "disk":
            metadata = storage_test.collect_metadata(None, binary)
            report = storage_test.parse_report(result["output"], run.params.disk_options, metadata, _disk_duration_sec(run.params))
            report.pop("raw_fio", None)
            result["storage_report"] = report
        return result

    def _deploy_custom_tool(self, transport: Any, tool: dict[str, Any], log: Any = None, on_step: Any = None) -> dict[str, Any]:
        def emit(text: str) -> None:
            if log:
                log(text)

        def run_build(command: str, timeout: int) -> tuple[Any, bool]:
            runner = getattr(transport, "run_stream", None)
            if callable(runner):
                return runner(command, timeout=timeout, on_output=emit), True
            return transport.run(command, timeout=timeout), False

        def step(key: str, status: str) -> None:
            if on_step:
                on_step(key, status)

        def run_install_script(source_dir: str) -> None:
            script = tool.get("install_script") or ""
            if not script.strip():
                step("install_script", "skipped")
                return
            step("install_script", "running")
            if log:
                log("执行工具安装脚本")
            result = execute_tool_script(
                transport, script, int(tool.get("install_timeout") or 1800), log,
                source=source_dir, source_dir=source_dir, tool=remote_path,
                tool_id=tool["id"], source_id=tool.get("source_id") or "",
            )
            if result is not None and result.exit_code != 0:
                detail = "\n".join(part for part in (result.stderr, result.stdout) if part)
                raise RuntimeError(f"工具安装脚本执行失败：{detail}")
            step("install_script", "done")

        def publish_binary() -> str:
            installed_path = tool_installed_path(tool)
            emit(f"安装工具命令到：{installed_path}")
            result = transport.run_privileged(
                f"install -d /usr/local/bin && install -m 0755 {shlex.quote(remote_path)} {shlex.quote(installed_path)}",
                timeout=60,
            )
            if result.exit_code != 0:
                raise RuntimeError(f"安装工具命令失败：{result.stderr or result.stdout}")
            return installed_path

        remote_path = f"/tmp/xibmc-stress-tools/custom_{tool['id']}_{tool['source_id']}" if tool.get("source_id") else f"/tmp/xibmc-stress-tools/custom_{tool['id']}"
        step("source_prepare", "running")
        binary = tool.get("binary_path") or ""
        source = tool.get("source_path") or ""
        source_id = tool.get("source_id") or ""
        remote_source = ""
        cached_binary = ""
        if source_id:
            record = stress_sources.get_source(source_id)
            if not record or not record.get("path"):
                raise RuntimeError("工具关联的源代码不存在")
            if not os.path.isdir(record["path"]):
                raise RuntimeError(f"工具关联的源代码目录不存在：{record['path']}")
            binary_name = tool_binary_name(tool)
            platform = stress_sources.target_platform(transport)
            cached = stress_sources.find_precompiled(source_id, platform, binary_name)
            if cached:
                cached_binary = cached["path"]
                emit(f"使用预编译二进制：{platform['os_family']} {platform['os_version']} {platform['arch']}，跳过编译")
            required_commands = ["gcc", "make", "python3"]
            if binary_name == "gpu_burn":
                required_commands.append("g++")
            missing_commands = [
                command for command in required_commands
                if transport.run(f"command -v {command}", timeout=15).exit_code != 0
            ]
            if missing_commands:
                emit(f"安装源代码编译依赖：{'、'.join(missing_commands)}")
                deps = transport.run(
                    "if command -v apt-get >/dev/null; then apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y build-essential python3; "
                    "elif command -v dnf >/dev/null; then dnf install -y gcc gcc-c++ make python3; "
                    "elif command -v yum >/dev/null; then yum install -y gcc gcc-c++ make python3; else exit 5; fi",
                    timeout=1200,
                )
                if deps.exit_code != 0:
                    raise RuntimeError(f"编译依赖安装失败：{deps.stderr or deps.stdout}")
            if binary_name == "gpu_burn":
                cuda = transport.run("command -v nvcc || test -x /usr/local/cuda/bin/nvcc", timeout=15)
                if cuda.exit_code != 0:
                    raise RuntimeError("gpu-burn 源码编译需要 CUDA Toolkit（nvcc），当前主机未检测到；请先安装匹配 GPU 驱动的 CUDA Toolkit 后重试")
            emit(f"上传源代码目录：{record['name']}")
            remote_source = f"/tmp/xibmc-stress-tools/source_{source_id}_{tool['id']}"
            pattern = f"[x]ibmc-stress-tools/source_{source_id}_{tool['id']}"
            stop_previous = (
                f"for pgid in $(ps -eo pgid=,args= | awk '/{pattern}/ {{print $1}}' | sort -u); do "
                f"kill -TERM -- -$pgid 2>/dev/null || true; done; sleep 1; "
                f"for pgid in $(ps -eo pgid=,args= | awk '/{pattern}/ {{print $1}}' | sort -u); do "
                f"kill -KILL -- -$pgid 2>/dev/null || true; done"
            )
            transport.run_privileged(stop_previous, timeout=30)
            cleanup_command = f"rm -rf {shlex.quote(remote_source)} {shlex.quote(remote_source + '.upload')}"
            cleanup = transport.run_privileged(cleanup_command, timeout=30)
            if cleanup.exit_code != 0:
                time.sleep(1)
                cleanup = transport.run_privileged(cleanup_command, timeout=30)
            if cleanup.exit_code != 0:
                raise RuntimeError(f"清理远端旧源码失败：{cleanup.stderr or cleanup.stdout}")
            step("source_prepare", "done")
            step("source_upload", "running")
            transport.put_dir(remote_source, record["path"], emit)
            step("source_upload", "done")
            build = tool.get("build_command") or ""
            if not build:
                if binary_name == "stress-ng":
                    build = "make -C {source} && cp {source}/stress-ng {tool}"
                elif binary_name == "gpu_burn":
                    build = "make -C {source} && cp {source}/gpu_burn {tool}"
                elif binary_name == "fio":
                    build = "sed -i 's/\\r$//' {source}/configure {source}/FIO-VERSION-GEN && cd {source} && bash ./configure && make -j$(nproc) && cp {source}/fio {tool}"
                else:
                    raise RuntimeError("源代码工具需要配置编译命令")
            command = build.format(source=remote_source, tool=remote_path)
            if "make -C" in command:
                command = command.replace("make -C", "make -j$(nproc) -C", 1)
            if binary_name == "gpu_burn":
                command = (
                    "export PATH=/usr/local/cuda/bin:$PATH; "
                    "export LD_LIBRARY_PATH=/usr/local/cuda/lib64:${LD_LIBRARY_PATH:-}; "
                    + command
                )
            step("compile", "running")
            emit(f"执行编译命令：{command}")
            result, streamed = run_build(command, 1800)
            if not streamed:
                for line in (result.stdout or "").splitlines()[-40:]:
                    emit(line)
                for line in (result.stderr or "").splitlines()[-40:]:
                    emit(line)
            if result.exit_code != 0:
                detail = "\n".join(part for part in (result.stderr, result.stdout) if part)
                raise RuntimeError(f"工具编译失败：{detail}")
            step("compile", "done")
            try:
                saved = stress_sources.save_precompiled(source_id, transport, remote_path, binary_name, platform)
                emit(f"预编译二进制已保存到本地源码目录：{saved['path']}")
            except Exception as exc:
                emit(f"预编译二进制保存失败，不影响本次安装：{exc}")
            chmod = transport.run(f"chmod +x {shlex.quote(remote_path)}", timeout=30)
            if chmod.exit_code != 0:
                raise RuntimeError(f"设置工具执行权限失败：{chmod.stderr or chmod.stdout}")
            run_install_script(remote_source)
            step("publish", "running")
            installed_path = publish_binary()
            step("publish", "done")
            return {"custom_tool": tool, "custom_path": remote_path, "installed_path": installed_path, "custom_command": tool["command"]}
        if cached_binary or binary:
            for key in ("source_prepare", "source_upload", "compile"):
                step(key, "skipped")
            emit(f"上传编译好的工具：{tool['name']}")
            transport.put_file(remote_path, cached_binary or binary)
            chmod = transport.run(f"chmod +x {shlex.quote(remote_path)}", timeout=30)
            if chmod.exit_code != 0:
                raise RuntimeError(f"设置工具执行权限失败：{chmod.stderr or chmod.stdout}")
        elif source:
            remote_source = f"{remote_path}_source"
            step("source_prepare", "done")
            step("source_upload", "running")
            transport.put_file(remote_source, source)
            step("source_upload", "done")
            step("compile", "running")
            build = tool.get("build_command") or ""
            if not build:
                raise RuntimeError(f"工具 {tool['name']} 未上传二进制，也未配置编译命令")
            build = build.format(source=remote_source, tool=remote_path)
            result, streamed = run_build(build, 900)
            if not streamed:
                for line in (result.stdout or "").splitlines()[-40:]:
                    emit(line)
                for line in (result.stderr or "").splitlines()[-40:]:
                    emit(line)
            if result.exit_code != 0:
                detail = "\n".join(part for part in (result.stderr, result.stdout) if part)
                raise RuntimeError(f"工具编译失败：{detail}")
            step("compile", "done")
            chmod = transport.run(f"chmod +x {shlex.quote(remote_path)}", timeout=30)
            if chmod.exit_code != 0:
                raise RuntimeError(f"设置工具执行权限失败：{chmod.stderr or chmod.stdout}")
        elif tool.get("source_text"):
            remote_source = f"{remote_path}_source"
            step("source_prepare", "done")
            step("source_upload", "running")
            transport.put_text(remote_source, tool["source_text"])
            step("source_upload", "done")
            step("compile", "running")
            build = tool.get("build_command") or ""
            if not build:
                raise RuntimeError(f"工具 {tool['name']} 未上传二进制，也未配置编译命令")
            result, streamed = run_build(build.format(source=remote_source, tool=remote_path), 900)
            if not streamed:
                for line in (result.stdout or "").splitlines()[-40:]:
                    emit(line)
                for line in (result.stderr or "").splitlines()[-40:]:
                    emit(line)
            if result.exit_code != 0:
                detail = "\n".join(part for part in (result.stderr, result.stdout) if part)
                raise RuntimeError(f"工具编译失败：{detail}")
            step("compile", "done")
            chmod = transport.run(f"chmod +x {shlex.quote(remote_path)}", timeout=30)
            if chmod.exit_code != 0:
                raise RuntimeError(f"设置工具执行权限失败：{chmod.stderr or chmod.stdout}")
        else:
            raise RuntimeError(f"工具 {tool['name']} 缺少源码或二进制")
        run_install_script(remote_source)
        step("publish", "running")
        installed_path = publish_binary()
        step("publish", "done")
        return {"custom_tool": tool, "custom_path": remote_path, "installed_path": installed_path, "custom_command": tool["command"]}

    def _run_remote_linux(self, run: RuntimeRun) -> None:
        from .logpull.transports import SshTransport

        transport = SshTransport(run.params.host, run.params.port or 22, run.params.username, run.params.password, timeout=60)
        transport.connect()

        def poll_remote(command: str, timeout: int = 30):
            from .logpull.transports import TransportError
            nonlocal transport
            for attempt in range(3):
                try:
                    return transport.run(command, timeout=timeout)
                except TransportError:
                    if attempt == 2:
                        raise
                    transport.close()
                    transport = SshTransport(run.params.host, run.params.port or 22, run.params.username, run.params.password, timeout=60)
                    transport.connect()
                    self._log(run, "SSH 连接超时，已自动重连并继续采集任务状态")

        base = f"/root/.xibmc-stress-{run.id}"
        processes: list[int] = []
        try:
            host_record = stress_hosts.get_host(run.host_id) if run.host_id else None
            installed = dict((host_record or {}).get("tools") or {})
            base_ready = bool(
                installed.get("installed_at")
                and installed.get("python3")
                and (installed.get("stress_ng") or installed.get("python_stress"))
                and transport.run("test -f /tmp/xibmc-stress-tools/stress_metrics.py", timeout=15).exit_code == 0
            )
            if base_ready:
                tools = installed
                self._log(run, "检测到压力测试工具已安装，跳过重复安装")
            else:
                if host_record:
                    raise RuntimeError("压力测试工具未安装，请先在测试主机工具配置列安装")
                self._log(run, f"SSH 已连接 {run.params.host}，检查并安装压力测试工具")
                tools = ensure_linux_tools(transport, lambda text: self._log(run, text))
            custom = stress_tools.get_tool(run.payload.get("tool") or "")
            if custom:
                if custom.get("builtin_tool"):
                    tools["effective_tool"] = custom["builtin_tool"]
            if host_record:
                custom_by_kind = {}
                deployed_sources: dict[str, dict[str, Any]] = {}
                for candidate in resolve_host_tools(host_record):
                    source_id = candidate.get("source_id") or ""
                    existing = {}
                    source_changed = False
                    for kind in candidate.get("kinds") or []:
                        deployed = (tools.get("custom_by_kind") or {}).get(kind) or {}
                        if deployed.get("custom_tool", {}).get("id") == candidate["id"]:
                            if deployed.get("custom_tool", {}).get("source_id", "") != candidate.get("source_id", ""):
                                source_changed = True
                                continue
                            paths = [deployed.get("installed_path"), deployed.get("custom_path")]
                            if any(path and transport.run(f"test -x {shlex.quote(path)}", timeout=15).exit_code == 0 for path in paths):
                                existing = deployed
                                break
                    if existing:
                        self._log(run, f"复用已安装工具：{candidate['name']}")
                        deployed = {**existing, "custom_tool": candidate, "custom_command": candidate["command"]}
                    elif tools.get("stress_ng") and not source_changed and "stress-ng" in candidate.get("name", "").lower():
                        self._log(run, f"复用系统已安装命令：{candidate['name']}")
                        continue
                    elif source_id and source_id in deployed_sources:
                        self._log(run, f"复用本次任务已编译源码：{candidate['name']}")
                        deployed = {**deployed_sources[source_id], "custom_tool": candidate, "custom_command": candidate["command"]}
                    else:
                        if host_record:
                            raise RuntimeError(f"关联测试工具未安装：{candidate['name']}，请先安装工具")
                        deployed = self._deploy_custom_tool(transport, stress_tools.get_tool_internal(candidate["id"]), lambda text: self._log(run, text))
                    if source_id:
                        deployed_sources[source_id] = deployed
                    for kind in candidate.get("kinds") or []:
                        custom_by_kind[kind] = deployed
                if custom_by_kind:
                    tools["custom_by_kind"] = custom_by_kind
            if run.host_id:
                stress_hosts.update_status(run.host_id, "connected", "压力测试运行中", tools)
            transport.run_privileged(f"mkdir -p {base}", timeout=30)
            kinds = selected_kinds(run.params, run.payload)
            if "disk" in kinds and (run.params.disk_options or {}).get("benchmark_mode") == "as_ssd":
                disk_tool = (tools.get("custom_by_kind") or {}).get("disk") or {}
                binary = disk_tool.get("custom_path") or disk_tool.get("installed_path") or ""
                if binary:
                    storage_test.ensure_ioengine(transport, binary, run.params.disk_options, lambda text: self._log(run, text))
            commands = {kind: linux_command(run.params, kind, tools, run.payload) for kind in kinds}
            run.command = "\n".join(f"[{kind}] {command}" for kind, command in commands.items())
            for kind, command in commands.items():
                log_path = shlex.quote(f"{base}/{kind}.log")
                rc_path = shlex.quote(f"{base}/{kind}.rc")
                script = f"{{ {command}; }} > {log_path} 2>&1; printf '%s\\n' $? > {rc_path}"
                launch = transport.run_privileged(f"setsid sh -c {shlex.quote(script)} >/dev/null 2>&1 & echo $!", timeout=30)
                processes.append(int(launch.stdout.strip().splitlines()[-1]))
                self._log(run, f"已启动 {kind.upper()}：{command}")
            offsets = {kind: 0 for kind in kinds}
            disk_only = kinds == ["disk"]
            disk_deadline = time.monotonic() + _disk_duration_sec(run.params) + 60
            next_metrics_at = 0.0
            disk_timed_out = False
            while not run.stop_event.is_set():
                if disk_only:
                    rc_result = poll_remote(f"if [ -f {base}/disk.rc ]; then cat {base}/disk.rc; fi")
                    if rc_result.stdout.strip().isdigit():
                        break
                    if time.monotonic() >= disk_deadline:
                        disk_timed_out = True
                        self._log(run, "[disk] 存储测试进程等待超时，正在终止远端进程")
                        break
                else:
                    done = poll_remote(f"ls {base}/*.rc 2>/dev/null | wc -l").stdout.strip()
                    if done.isdigit() and int(done) >= len(kinds):
                        break
                if run.stop_event.is_set():
                    break
                if time.monotonic() >= next_metrics_at:
                    try:
                        run.metrics.append(_remote_metrics(transport))
                        self._update_run_progress(run, log_transitions=True)
                        if time.time() - run.last_persist >= 5:
                            self._persist(run)
                    except Exception as exc:
                        self._log(run, f"资源采样失败：{exc}")
                    finally:
                        next_metrics_at = time.monotonic() + 2
                if run.stop_event.is_set():
                    break
                if not disk_only:
                    for kind in kinds:
                        if kind == "disk":
                            continue
                        if run.stop_event.is_set():
                            break
                        result = poll_remote(f"cat {base}/{kind}.log 2>/dev/null")
                        text = result.stdout or ""
                        previous = offsets[kind]
                        if len(text) > previous:
                            for line in text[previous:].splitlines():
                                if line.strip(): self._log(run, f"[{kind}] {line}")
                            offsets[kind] = len(text)
                run.stop_event.wait(0.1)
            if run.stop_event.is_set() or disk_timed_out:
                terminate = "; ".join(f"kill -TERM -- -{pid} 2>/dev/null || true" for pid in processes)
                force = "; ".join(f"kill -KILL -- -{pid} 2>/dev/null || true" for pid in processes)
                if terminate:
                    transport.run_privileged(f"{terminate}; sleep 1; {force}", timeout=20)
                    self._log(run, "远程压力测试进程已终止" if not disk_timed_out else "[disk] 存储测试进程已超时终止")
                    processes.clear()
            if disk_only:
                transport.close()
                from .logpull.transports import SshTransport

                transport = SshTransport(run.params.host, run.params.port, run.params.username, run.params.password, timeout=30)
                transport.connect()
            results = {}
            storage_reports = {}
            gpu_report = None
            for kind in kinds:
                rc = poll_remote(f"cat {base}/{kind}.rc 2>/dev/null").stdout.strip()
                log_command = f"cat {base}/{kind}.log 2>/dev/null" if kind == "disk" or is_gpu_kind(kind) else f"tail -n 80 {base}/{kind}.log 2>/dev/null"
                log = transport.read_text(f"{base}/{kind}.log") if kind == "disk" else poll_remote(log_command).stdout
                if kind == "disk":
                    if not rc:
                        try:
                            json.loads(log[log.find("{"):])
                        except (ValueError, TypeError):
                            pass
                        else:
                            rc = "0"
                    filename = str((run.params.disk_options or {}).get("filename") or "")
                    metadata = storage_test.collect_device_metadata(transport, filename or "/root/xibmc-fio-disk.dat")
                    report = storage_test.parse_report(log, run.params.disk_options, metadata, _disk_duration_sec(run.params))
                    report.pop("raw_fio", None)
                    storage_reports[kind] = report
                    if filename:
                        transport.run(storage_test.cleanup_fio_files(filename), timeout=30)
                results[kind] = {"exit_code": int(rc) if rc.isdigit() else -1, "log_tail": log[-1000:] if kind == "disk" else log[-8000:]}
                if kind in storage_reports:
                    results[kind]["storage_report"] = storage_reports[kind]
                gpu_deployed = (tools.get("custom_by_kind") or {}).get("gpu") or {}
                gpu_burn_selected = tool_binary_name(gpu_deployed.get("custom_tool") or {}) == "gpu_burn"
                if kind == "gpu" and (gpu_burn_selected or tools.get("effective_tool") == "gpu_burn" or run.payload.get("tool") == "gpu_burn" or "gpu_burn" in log):
                    from .gpu_test import build_report

                    gpu_report = build_report(log, run.metrics, kind_duration_min(run.params, kind) * 60, int(rc) if rc.isdigit() else -1)
                    results[kind]["gpu_report"] = gpu_report
                if not rc.isdigit():
                    detail = log[-1000:].strip() or "未获取到进程退出码，请检查运行目录空间和远端进程状态"
                    results[kind]["error"] = detail
                    self._log(run, f"[{kind}] {detail}")
                elif kind == "disk" and int(rc) != 0:
                    detail = log[-2000:].strip() or "fio 未返回错误详情"
                    self._log(run, f"[disk] fio 退出码 {rc}：{detail}")
                if rc.isdigit() and int(rc) == 0:
                    self._complete_run_kind(run, kind)
            run.result = {"kinds": results, "tools": tools}
            if storage_reports:
                run.result["storage_report"] = next(iter(storage_reports.values()))
            if gpu_report:
                run.result["gpu_report"] = gpu_report
            if any(item["exit_code"] != 0 for item in results.values()) and not run.stop_event.is_set():
                raise RuntimeError("至少一个压力测试进程返回非零退出码")
        finally:
            for pid in processes:
                try: transport.run_privileged(f"kill -TERM -{pid} 2>/dev/null || true", timeout=10)
                except Exception: pass
            transport.close()

    def _run_windows(self, run: RuntimeRun) -> None:
        from .logpull.transports import WinrmTransport
        from .stress import build_windows_remote_command

        transport = WinrmTransport(run.params.host, run.params.port or 5985, run.params.username, run.params.password, timeout=60)
        transport.connect()
        try:
            results = {}
            for kind in selected_kinds(run.params, run.payload):
                params = StressParams(**{**run.params.__dict__, "kind": kind})
                command = build_windows_remote_command(params)
                run.command = command
                self._log(run, f"Windows {kind.upper()} 压测启动")
                result = transport.run(command, timeout=run.params.duration_min * 60 + 60)
                if result.exit_code != 0:
                    raise RuntimeError(f"Windows {kind.upper()} 压测失败：{result.stderr or result.stdout}")
                results[kind] = {"exit_code": result.exit_code, "stdout": result.stdout[-8000:], "stderr": result.stderr[-4000:]}
                if result.exit_code == 0:
                    self._complete_run_kind(run, kind)
            run.result = {"kinds": results}
        finally:
            transport.close()


manager = RuntimeManager()


def resolve_host_tools(host: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = stress_tools.list_tools()
    selected = stress_tools.get_tool(host.get("tool") or "")
    if selected and not selected.get("builtin_tool"):
        return stress_tools.tool_source_variants(selected)
    resolved: list[dict[str, Any]] = []
    for kind in host.get("kinds") or []:
        keyword = "gpu-burn" if kind == "gpu" else "stress-ng"
        match = next((item for item in candidates if (item.get("source_id") or item.get("source_ids")) and kind in item.get("kinds", []) and keyword in item.get("name", "").lower()), None)
        if match and all(item["id"] != match["id"] for item in resolved):
            resolved.extend(stress_tools.tool_source_variants(match))
    return resolved


def check_tool_availability(tool_id: str, host_id: str) -> dict[str, Any]:
    from .logpull.transports import SshTransport, WinrmTransport

    host = stress_hosts.get_host(host_id)
    if not host:
        raise KeyError("主机不存在")
    tool = stress_tools.get_tool_internal(tool_id)
    if not tool:
        raise KeyError("工具不存在")
    if host.get("transport") == "winrm":
        transport = WinrmTransport(host["host"], host.get("port") or 5985, host["username"], host["password"], timeout=60)
    else:
        transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
    checks: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    transport.connect()
    try:
        if transport.os_family == "windows":
            checks.append({"name": "Windows 内置压测", "ok": True, "detail": "使用系统内置能力"})
        elif any(tool.get(key) for key in ("source_id", "source_path", "source_text", "binary_path")):
            python = transport.run("command -v python3", timeout=15)
            checks.append({"name": "Python 3 依赖", "ok": python.exit_code == 0, "required": True, "detail": python.stdout.strip() or "未安装 Python 3"})
            if tool.get("source_id"):
                for dependency in ("gcc", "make"):
                    result = transport.run(f"command -v {dependency}", timeout=15)
                    checks.append({"name": f"{dependency} 编译依赖", "ok": result.exit_code == 0, "required": False, "detail": result.stdout.strip() or f"未安装 {dependency}"})
            paths = tool_deployment_paths(tool, (host.get("tools") or {}).get("custom_by_kind") or {})
            available_path = ""
            preferred = tool_installed_path(tool)
            for path in [preferred, *sorted(paths - {preferred})]:
                result = transport.run(f"test -x {shlex.quote(path)}", timeout=15)
                if result.exit_code == 0:
                    available_path = path
                    break
            checks.append({"name": tool["name"], "ok": bool(available_path), "detail": available_path or "工具未安装或不可执行"})
            if "gpu" in (tool.get("kinds") or []):
                library = transport.run("find /usr/local -path '*/lib64/libcuda.so.1' -print -quit 2>/dev/null", timeout=20).stdout.strip()
                checks.append({"name": "CUDA 运行依赖", "ok": bool(library), "required": True, "detail": library or "未找到 libcuda.so.1"})
        else:
            engine = tool.get("builtin_tool") or ""
            if engine in ("stress-ng", "memory-stress-ng", "memory-stress-ng-floor"):
                result = transport.run("command -v stress-ng", timeout=15)
                checks.append({"name": "stress-ng", "ok": result.exit_code == 0, "detail": result.stdout.strip() or "未找到 stress-ng"})
            elif engine == "gpu_burn":
                result = transport.run("command -v gpu_burn || test -x ./gpu_burn", timeout=15)
                checks.append({"name": "gpu_burn", "ok": result.exit_code == 0, "detail": "已找到 gpu_burn" if result.exit_code == 0 else "未找到 gpu_burn"})
            elif engine == "cuda-driver":
                library = transport.run("find /usr/local -path '*/lib64/libcuda.so.1' -print -quit 2>/dev/null", timeout=20).stdout.strip()
                worker = transport.run("test -f /tmp/xibmc-stress-tools/gpu_stress_worker.py", timeout=15)
                checks.append({"name": "CUDA Driver API", "ok": bool(library) and worker.exit_code == 0, "detail": library or "未找到 libcuda.so.1"})
            elif engine == "musa-stress":
                result = transport.run("command -v musa-stress", timeout=15)
                checks.append({"name": "musa-stress", "ok": result.exit_code == 0, "detail": result.stdout.strip() or "未找到 musa-stress"})
            else:
                checks.append({"name": tool["name"], "ok": False, "detail": "该工具未配置可检查的执行引擎"})
        available = bool(checks) and all(item["ok"] for item in checks if item.get("required", True))
        return {"ok": True, "available": available, "tool": stress_tools.get_tool(tool_id), "checks": checks}
    finally:
        transport.close()


def _check_host_tools_detailed(host_id: str) -> dict[str, Any]:
    from .logpull.transports import SshTransport, WinrmTransport

    host = stress_hosts.get_host(host_id)
    if not host:
        raise KeyError("主机不存在")
    if host.get("transport") == "winrm":
        transport = WinrmTransport(host["host"], host.get("port") or 5985, host["username"], host["password"], timeout=60)
    else:
        transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
    checks: list[dict[str, Any]] = []
    installed_tools = dict(host.get("tools") or {})
    try:
        jobs = json.loads(storage.get_setting("stress.install.jobs", "[]"))
        successful = sorted(
            (item for item in jobs if isinstance(item, dict) and item.get("host_id") == host_id and item.get("status") == "done" and item.get("tools")),
            key=lambda item: float(item.get("created_at") or 0),
            reverse=True,
        )
        if successful:
            installed_tools.update(successful[0]["tools"])
            installed_tools["custom_by_kind"] = {
                **((host.get("tools") or {}).get("custom_by_kind") or {}),
                **(successful[0]["tools"].get("custom_by_kind") or {}),
            }
    except (TypeError, ValueError):
        pass
    transport.connect()
    try:
        if transport.os_family == "windows":
            checks.append({"name": "Windows 内置压测", "ok": True, "required": True, "detail": "使用系统内置能力"})
        else:
            def add(name: str, command: str, detail: str, required: bool = True, timeout: int = 15) -> None:
                result = transport.run(command, timeout=timeout)
                checks.append({"name": name, "ok": result.exit_code == 0, "required": required, "detail": detail if result.exit_code == 0 else "未安装或不可用"})

            add("Python 3", "command -v python3", "Python 3 可用")
            kinds = host.get("kinds") or []
            stress_ng = transport.run("command -v stress-ng", timeout=15)
            if any(kind in CPU_KINDS or kind == "memory" for kind in kinds):
                add("CPU / 内存压测脚本", "test -f /tmp/xibmc-stress-tools/stress_worker.py", "Python 备用压测脚本已部署")
            checks.append({
                "name": "stress-ng", "ok": stress_ng.exit_code == 0, "required": "disk" in kinds,
                "detail": stress_ng.stdout.strip() if stress_ng.exit_code == 0 else "未安装，使用 Python 备用引擎",
            })
            if "disk" in kinds and stress_ng.exit_code != 0:
                checks.append({"name": "硬盘压测引擎", "ok": False, "required": True, "detail": "硬盘压测需要 stress-ng"})
            add("资源采样脚本", "test -f /tmp/xibmc-stress-tools/stress_metrics.py", "资源采样脚本已部署")
            candidates = resolve_host_tools(host)
            installed_by_kind = installed_tools.get("custom_by_kind") or {}
            for tool in candidates:
                paths = tool_deployment_paths(tool, installed_by_kind)
                available_path = ""
                preferred = tool_installed_path(tool)
                for path in [preferred, *sorted(paths - {preferred})]:
                    if transport.run(f"test -x {shlex.quote(path)}", timeout=15).exit_code == 0:
                        available_path = path
                        break
                checks.append({"name": tool["name"], "ok": bool(available_path), "required": True, "detail": available_path or "工具未安装或不可执行"})
            if "gpu" in kinds and not any("gpu" in (tool.get("kinds") or []) for tool in candidates):
                selected = stress_tools.get_tool(host.get("tool") or "")
                engine = (selected or {}).get("builtin_tool") or host.get("tool") or "auto"
                if engine == "gpu_burn":
                    add("gpu_burn", "command -v gpu_burn || test -x ./gpu_burn", "gpu_burn 可用")
                elif engine == "musa-stress":
                    add("musa-stress", "command -v musa-stress", "musa-stress 可用")
                else:
                    library = transport.run("find /usr/local -path '*/lib64/libcuda.so.1' -print -quit 2>/dev/null", timeout=20).stdout.strip()
                    worker = transport.run("test -f /tmp/xibmc-stress-tools/gpu_stress_worker.py", timeout=15).exit_code == 0
                    checks.append({"name": "CUDA Driver API", "ok": bool(library) and worker, "required": engine != "auto", "detail": library or "未找到 libcuda.so.1"})
                    if engine == "auto":
                        fallback = transport.run("command -v gpu_burn || test -x ./gpu_burn", timeout=15).exit_code == 0
                        checks.append({"name": "gpu_burn 备用引擎", "ok": fallback, "required": False, "detail": "gpu_burn 可用" if fallback else "未找到 gpu_burn"})
                        checks.append({"name": "GPU 压测引擎", "ok": (bool(library) and worker) or fallback, "required": True, "detail": "CUDA 或 gpu_burn 至少一项可用" if (bool(library) and worker) or fallback else "CUDA 与 gpu_burn 均不可用"})
        available = all(item["ok"] for item in checks if item.get("required", True))
        stress_hosts.update_status(host_id, host.get("connection_status") or "connected", host.get("message") or "", installed_tools)
        return {"ok": True, "available": available, "tool": stress_tools.get_tool(tool_id), "checks": checks}
    finally:
        transport.close()


def detected_gpu_versions(driver_detail: str, cuda_detail: str) -> tuple[str, str]:
    driver_match = re.search(r",\s*([0-9]+(?:\.[0-9]+)+)\s*$", driver_detail)
    if not driver_match:
        driver_match = re.search(r"\b([0-9]+\.[0-9]+(?:\.[0-9]+)+)\b", driver_detail)
    cuda_match = re.search(r"\b(?:cuda_|release\s+)([0-9]+\.[0-9]+)\b", cuda_detail, re.IGNORECASE)
    if not cuda_match:
        cuda_match = re.search(r"\b([0-9]+\.[0-9]+)\b", cuda_detail)
    return (driver_match.group(1) if driver_match else "", cuda_match.group(1) if cuda_match else "")


def check_host_tools(host_id: str, tool_id: str = "", source_id: str = "", component: str = "", vendor: str = "") -> dict[str, Any]:
    from .logpull.transports import SshTransport, WinrmTransport

    host = stress_hosts.get_host(host_id)
    if not host:
        raise KeyError("主机不存在")
    if host.get("transport") == "winrm":
        transport = WinrmTransport(host["host"], host.get("port") or 5985, host["username"], host["password"], timeout=60)
    else:
        transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
    checks: list[dict[str, Any]] = []
    transport.connect()
    try:
        apply_detected_system(host, transport)
        host = stress_hosts.get_host(host_id) or host
        if component:
            component_commands = {
                ("nvidia", "driver"): ("NVIDIA 驱动", "command -v nvidia-smi >/dev/null 2>&1 || test -x /usr/bin/nvidia-smi || test -x /usr/local/bin/nvidia-smi"),
                ("nvidia", "cuda"): ("CUDA Toolkit", "command -v nvcc || test -x /usr/local/cuda/bin/nvcc"),
                ("ascend", "driver"): ("Ascend 驱动 / 固件", "command -v npu-smi && npu-smi info"),
                ("ascend", "cann"): ("Ascend CANN", "command -v ccec || test -x /usr/local/Ascend/ascend-toolkit/latest/bin/ccec"),
            }
            name, command = component_commands.get((vendor, component), (component, ""))
            if not command:
                raise ValueError(f"不支持的组件检测：{vendor}/{component}")
            result = transport.run(command, timeout=30)
            detail = (result.stdout or result.stderr).strip() if result.exit_code == 0 else "未安装或不可用"
            if vendor == "nvidia" and component == "driver" and result.exit_code == 0:
                version = transport.run("nvidia-smi --query-gpu=driver_version --format=csv,noheader,nounits 2>/dev/null | head -1 || true", timeout=20).stdout.strip()
                if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", version):
                    version = transport.run("modinfo -F version nvidia 2>/dev/null || cat /sys/module/nvidia/version 2>/dev/null || true", timeout=20).stdout.strip()
                driver_version, _ = detected_gpu_versions(version, "")
                if driver_version:
                    detail = driver_version
            elif vendor == "nvidia" and component == "cuda" and result.exit_code == 0:
                version = transport.run("nvcc --version 2>/dev/null || /usr/local/cuda/bin/nvcc --version 2>/dev/null", timeout=20).stdout.strip()
                _, cuda_version = detected_gpu_versions("", version)
                if cuda_version:
                    detail = cuda_version
            elif vendor == "ascend" and component == "cann" and result.exit_code == 0:
                version = transport.run("ccec --version 2>/dev/null || /usr/local/Ascend/ascend-toolkit/latest/bin/ccec --version 2>/dev/null", timeout=20).stdout.strip()
                if version.strip():
                    detail = version.strip().splitlines()[0]
            checks.append({"name": name, "ok": result.exit_code == 0, "required": True, "detail": detail, "category": "dependency"})
            candidates = []
            dependency_text = ""
        elif transport.os_family == "windows":
            version = transport.run("cmd /c ver", timeout=15).stdout.strip()
            checks.append({"name": "Windows 内置压测", "ok": True, "required": True, "detail": version or "已安装"})
        else:
            def add(name: str, command: str, required: bool = True, version_command: str = "") -> None:
                result = transport.run(command, timeout=20)
                ok = result.exit_code == 0
                detail = result.stdout.strip() if ok else "未安装"
                if ok and version_command:
                    version = transport.run(version_command, timeout=20)
                    if version.exit_code == 0 and version.stdout.strip():
                        detail = version.stdout.strip().splitlines()[0]
                    elif not detail:
                        detail = "已安装（版本未知）"
                checks.append({"name": name, "ok": ok, "required": required, "detail": detail})

            if tool_id:
                specific_tool = stress_tools.get_tool_internal(tool_id)
                candidates = stress_tools.tool_source_variants(specific_tool) if specific_tool else []
                if source_id:
                    candidates = [candidate for candidate in candidates if candidate.get("source_id") == source_id]
            else:
                candidates = resolve_host_tools(host)
            if tool_id:
                candidates = [candidate for candidate in candidates if candidate.get("id") == tool_id and (not source_id or candidate.get("source_id") == source_id)]
            dependency_parts = [str(tool.get("dependencies") or "") for tool in candidates]
            for tool in candidates:
                for source_id_value in tool.get("source_ids") or [tool.get("source_id")]:
                    source = stress_sources.get_source(source_id_value) if source_id_value else None
                    if source:
                        dependency_parts.append(str(source.get("dependencies") or ""))
            dependency_text = " ".join(dependency_parts).lower()
            if candidates:
                detected_paths: dict[str, str] = {}
                for tool in candidates:
                    paths = tool_deployment_paths(tool, (host.get("tools") or {}).get("custom_by_kind") or {})
                    path = ""
                    for candidate_path in dict.fromkeys(paths):
                        if transport.run(f"test -x {shlex.quote(candidate_path)}", timeout=15).exit_code == 0:
                            path = candidate_path
                            break
                    if not path:
                        located = transport.run(f"command -v {shlex.quote(tool_binary_name(tool))}", timeout=15)
                        if located.exit_code == 0 and located.stdout.strip():
                            path = located.stdout.strip().splitlines()[0]
                    executable = bool(path)
                    version = transport.run(f"{shlex.quote(path)} --version", timeout=20) if executable else None
                    detail = path or "未安装"
                    if version and version.exit_code == 0 and version.stdout.strip():
                        detail = version.stdout.strip().splitlines()[0]
                    checks.append({
                        "name": tool["name"], "display_name": tool_binary_name(tool),
                        "tool_id": tool["id"], "source_id": tool.get("source_id") or "",
                        "ok": executable, "required": True, "detail": detail, "category": "parameter",
                    })
                    if path:
                        detected_paths[f"{tool.get('source_id') or ''}:{tool['id']}"] = path
                for binary_name in dict.fromkeys(tool_binary_name(tool) for tool in candidates):
                    parameter_check = next((
                        item for item in checks
                        if item.get("category") == "parameter"
                        and item.get("display_name") == binary_name
                    ), None)
                    if parameter_check:
                        checks.append({
                            "name": binary_name, "ok": parameter_check["ok"],
                            "required": True, "detail": parameter_check["detail"],
                        })
                    elif not any(item["name"] == binary_name for item in checks):
                        add(binary_name, f"command -v {shlex.quote(binary_name)}", True, f"{shlex.quote(binary_name)} --version")
            else:
                engine = host.get("tool") or "auto"
                if engine in ("stress-ng", "memory-stress-ng", "memory-stress-ng-floor"):
                    add("stress-ng", "command -v stress-ng", "disk" in (host.get("kinds") or []), "stress-ng --version")
                elif engine == "gpu_burn":
                    add("gpu_burn", "command -v gpu_burn || test -x ./gpu_burn", True, "gpu_burn --version")
                elif engine == "musa-stress":
                    add("musa-stress", "command -v musa-stress", True, "musa-stress --version")
                elif engine == "cuda-driver":
                    add("CUDA Driver API", "find /usr/local -path '*/lib64/libcuda.so.1' -print -quit", True)
                elif "gpu" in (host.get("kinds") or []):
                    add("CUDA Driver API", "find /usr/local -path '*/lib64/libcuda.so.1' -print -quit", False)
                    add("gpu_burn", "command -v gpu_burn || test -x ./gpu_burn", False, "gpu_burn --version")
                else:
                    add("stress-ng", "command -v stress-ng", "disk" in (host.get("kinds") or []), "stress-ng --version")

            if not tool_id or "python" in dependency_text:
                add("Python 3", "command -v python3", True, "python3 --version")
            if not tool_id or "gcc" in dependency_text:
                add("gcc", "command -v gcc", False, "gcc --version")
            if not tool_id or "make" in dependency_text:
                add("make", "command -v make", False, "make --version")
            if not tool_id or "cuda" in dependency_text:
                add("GPU 设备", "lspci -nn 2>/dev/null | grep -iE 'vga|3d|display|nvidia'", True)
                add("NVIDIA 驱动", "nvidia-smi --query-gpu=name,driver_version --format=csv,noheader", True)
                add("CUDA Toolkit", "command -v nvcc || test -x /usr/local/cuda/bin/nvcc", True, "nvcc --version 2>/dev/null || /usr/local/cuda/bin/nvcc --version")
                add("CUDA 运行库", "find /usr/local -path '*/lib64/libcuda.so.1' -print -quit", False)
        available = bool(checks) and all(item["ok"] for item in checks if item.get("required", True))
        if transport.os_family != "windows":
            tools = dict(host.get("tools") or {})
            by_kind = dict(tools.get("custom_by_kind") or {})
            for tool in candidates:
                check = next((
                    item for item in checks
                    if item.get("tool_id") == tool["id"]
                    and (not tool.get("source_id") or item.get("source_id") == tool["source_id"])
                ), None)
                if check and check["ok"]:
                    path = detected_paths.get(f"{tool.get('source_id') or ''}:{tool['id']}") or tool_installed_path(tool)
                    deployed_tool = {
                        "custom_tool": tool,
                        "custom_path": path,
                        "installed_path": path,
                        "custom_command": (tool.get("kind_commands") or {}).get((tool.get("kinds") or [""])[0]) or tool.get("command", ""),
                        "version": check.get("detail") if re.search(r"\d+\.\d+", str(check.get("detail") or "")) else "",
                    }
                    tools.update(deployed_tool)
                    for kind in tool.get("kinds") or []:
                        by_kind[kind] = {
                            **deployed_tool,
                            "custom_command": (tool.get("kind_commands") or {}).get(kind) or tool.get("command", ""),
                        }
                else:
                    for kind in tool.get("kinds") or []:
                        deployed = by_kind.get(kind) or {}
                        deployed_tool = deployed.get("custom_tool") or {}
                        if deployed_tool.get("id") == tool["id"] and (
                            not tool.get("source_id") or deployed_tool.get("source_id") == tool["source_id"]
                        ):
                            by_kind.pop(kind, None)
                    top_tool = tools.get("custom_tool") or {}
                    if top_tool.get("id") == tool["id"] and (
                        not tool.get("source_id") or top_tool.get("source_id") == tool["source_id"]
                    ):
                        for key in ("custom_tool", "custom_path", "installed_path", "custom_command"):
                            tools.pop(key, None)
            tools["custom_by_kind"] = by_kind
            stress_check = next((item for item in checks if item["name"] == "stress-ng"), None)
            if stress_check:
                tools["stress_ng"] = bool(stress_check["ok"])
            for key, name in (("cuda_driver", "NVIDIA 驱动"), ("cuda_toolkit", "CUDA Toolkit")):
                check = next((item for item in checks if item["name"] == name), None)
                if check:
                    tools[key] = bool(check["ok"])
                    detail = str(check.get("detail") or "")
                    driver_version, cuda_version = detected_gpu_versions(
                        detail if key == "cuda_driver" else "",
                        detail if key == "cuda_toolkit" else "",
                    )
                    version = driver_version if key == "cuda_driver" else cuda_version
                    tools[f"{key}_version"] = version if check["ok"] else ""
            gpu_environment = dict(tools.get("gpu_environment") or {})
            if "cuda_driver" in tools:
                _, cached_cuda_version = detected_gpu_versions("", str(gpu_environment.get("cuda_version") or ""))
                gpu_environment.update({
                    "driver_version": tools.get("cuda_driver_version") or "",
                    "cuda_version": tools.get("cuda_toolkit_version") or cached_cuda_version,
                    "checked_at": tools["checked_at"],
                })
                tools["gpu_environment"] = gpu_environment
            if not tool_id:
                tools["available"] = available
            tools["checked_at"] = time.time()
            if not tool_id and available:
                tools["installed_at"] = tools.get("installed_at") or tools["checked_at"]
            elif not tool_id:
                tools.pop("installed_at", None)
            stress_hosts.update_status(
                host_id, "connected", "登录成功，压力测试工具已检测", tools,
            )
        else:
            stress_hosts.update_status(
                host_id, "connected", "登录成功，Windows 内置压测能力已检测",
                {**(host.get("tools") or {}), "available": available, "checked_at": time.time()},
            )
        dependency_names = {"Python 3", "gcc", "make", "CUDA 运行库"}
        tool_checks = [
            {"name": item["name"], "ok": item["ok"], "detail": item["detail"]}
            for item in checks if item["name"] not in dependency_names
        ]
        tool_states = {
            f"{item['source_id']}:{item['tool_id']}": {
                "ok": item["ok"], "detail": item["detail"], "name": item["name"],
            }
            for item in checks if item.get("tool_id")
        }
        display_checks = [
            {"name": item.get("display_name") or item["name"], "ok": item["ok"], "detail": item["detail"]}
            for item in checks if (component and item.get("category") == "dependency")
            or (tool_id and item.get("category") == "parameter")
            or (not tool_id and not component and item.get("category") != "parameter")
        ]
        return {"ok": True, "available": available, "checks": checks, "tools": tool_checks, "tool_states": tool_states, "display_checks": display_checks}
    finally:
        transport.close()


def uninstall_host_tool(tool_id: str, host_id: str, source_id: str = "") -> dict[str, Any]:
    from .logpull.transports import SshTransport

    host = stress_hosts.get_host(host_id)
    if not host:
        raise KeyError("主机不存在")
    tool = stress_tools.get_tool_internal(tool_id)
    if not tool:
        raise KeyError("工具不存在")
    if host.get("transport") == "winrm":
        raise RuntimeError("WinRM 自定义工具卸载暂不支持")
    tools = dict(host.get("tools") or {})
    installed_by_kind = dict(tools.get("custom_by_kind") or {})
    current_entries = {
        kind: deployed for kind, deployed in installed_by_kind.items()
        if (deployed.get("custom_tool") or {}).get("id") == tool_id and (not source_id or (deployed.get("custom_tool") or {}).get("source_id") == source_id)
    }
    other_entries = {
        kind: deployed for kind, deployed in installed_by_kind.items()
        if (deployed.get("custom_tool") or {}).get("id") != tool_id or (source_id and (deployed.get("custom_tool") or {}).get("source_id") != source_id)
    }
    current_paths: set[str] = set()
    current_paths.add(tool_installed_path(tool))
    current_paths.update(deployed.get("custom_path") for deployed in current_entries.values() if deployed.get("custom_path"))
    current_paths.update(deployed.get("installed_path") for deployed in current_entries.values() if deployed.get("installed_path"))
    if tool.get("source_id"):
        current_paths.add(f"/tmp/xibmc-stress-tools/custom_{tool_id}_{tool['source_id']}")
    if not other_entries:
        current_paths.add(f"/tmp/xibmc-stress-tools/custom_{tool_id}")
    other_paths = {deployed.get("custom_path") for deployed in other_entries.values() if deployed.get("custom_path")}
    other_paths.update(deployed.get("installed_path") for deployed in other_entries.values() if deployed.get("installed_path"))
    other_paths.update(
        tool_installed_path(deployed["custom_tool"])
        for deployed in other_entries.values()
        if deployed.get("custom_tool", {}).get("id")
    )
    remove_paths = current_paths - other_paths
    source_id = source_id or tool.get("source_id") or ""
    same_source_remaining = any(
        (deployed.get("custom_tool") or {}).get("source_id") == source_id
        for deployed in other_entries.values()
    ) if source_id else True
    if source_id:
        remove_paths.add(f"/tmp/xibmc-stress-tools/source_{source_id}_{tool_id}")
        remove_paths.add(f"/tmp/xibmc-stress-tools/source_{source_id}_{tool_id}.upload")
        remove_paths.add(f"/tmp/xibmc-stress-tools/custom_{tool_id}_{source_id}")
        if not same_source_remaining:
            remove_paths.add(f"/tmp/xibmc-stress-tools/source_{source_id}")
    transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
    transport.connect()
    try:
        uninstall_script = tool.get("uninstall_script") or ""
        if uninstall_script.strip():
            installed_paths = sorted(path for path in current_paths if path)
            primary_path = next(
                (deployed.get("installed_path") or deployed.get("custom_path") for deployed in current_entries.values() if deployed.get("installed_path") or deployed.get("custom_path")),
                tool_installed_path(tool),
            )
            result = execute_tool_script(
                transport, uninstall_script, int(tool.get("uninstall_timeout") or 300),
                tool=primary_path, paths=" ".join(shlex.quote(path) for path in installed_paths),
                tool_id=tool_id, source_id=source_id,
                source=f"/tmp/xibmc-stress-tools/source_{source_id}_{tool_id}" if source_id else "",
            )
            if result is not None and result.exit_code != 0:
                detail = "\n".join(part for part in (result.stderr, result.stdout) if part)
                raise RuntimeError(f"工具卸载脚本执行失败：{detail}")
        command = "rm -rf " + " ".join(shlex.quote(path) for path in sorted(remove_paths))
        result = transport.run_privileged(command, timeout=60)
        if result.exit_code != 0:
            raise RuntimeError(result.stderr or result.stdout or "工具卸载失败")
        for kind in current_entries:
            installed_by_kind.pop(kind, None)
        top_tool = tools.get("custom_tool") or {}
        if top_tool.get("id") == tool_id and (not source_id or top_tool.get("source_id") == source_id):
            for key in ("custom_tool", "custom_path", "installed_path", "custom_command"):
                tools.pop(key, None)
        tools["custom_by_kind"] = installed_by_kind
        source_name = str((stress_sources.get_source(source_id) or {}).get("name") or "").lower()
        if "stress-ng" in source_name:
            tools["stress_ng"] = False
        if "gpu-burn" in source_name or "gpu_burn" in source_name:
            tools["gpu_burn"] = False
        stress_hosts.update_status(host_id, host.get("connection_status") or "connected", host.get("message") or "", tools)
        operation_logs.record("UNINSTALL", f"tool:{tool_id}", 200, 0, f"工具已卸载：{tool['name']}")
        return {"ok": True, "removed_paths": sorted(remove_paths)}
    finally:
        transport.close()


@dataclass
class InstallJob:
    id: str
    host_id: str
    tool_id: str = ""
    source_id: str = ""
    tool_name: str = ""
    source_name: str = ""
    failed_step: str = ""
    status: str = "running"
    progress: int = 0
    logs: list[str] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    current_step: str = ""
    tools: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    stop_event: threading.Event = field(default_factory=threading.Event, repr=False)

    def summary(self) -> dict[str, Any]:
        selected = stress_tools.get_tool_internal(self.tool_id) or {}
        source_id = self.source_id or selected.get("source_id") or ""
        return {
            "id": self.id, "host_id": self.host_id, "tool_id": self.tool_id, "source_id": self.source_id, "status": self.status,
            "tool_name": self.tool_name or str(selected.get("name") or ""),
            "source_name": self.source_name or str((stress_sources.get_source(source_id) or {}).get("name") or "") if source_id else self.source_name,
            "failed_step": self.failed_step,
            "progress": self.progress, "logs": self.logs[-1000:], "steps": self.steps,
            "current_step": self.current_step,
            "tools": self.tools, "error": self.error,
            "created_at": self.created_at, "updated_at": self.updated_at,
        }


class InstallManager:
    _KEY = "stress.install.jobs"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, InstallJob] = {}
        self._restored = False

    def _persist(self) -> None:
        items = [job.summary() for job in self._jobs.values()]
        storage.set_setting(self._KEY, json.dumps(items, ensure_ascii=False))

    def _install_scope(self, host_id: str, tool_id: str = "", source_id: str = "") -> tuple[str, set[str]]:
        host = stress_hosts.get_host(host_id) or {}
        endpoint = f"{host.get('host') or ''}:{host.get('port') or 22}"
        tool = stress_tools.get_tool_internal(tool_id) if tool_id else None
        sources = {source_id} if source_id else set((tool or {}).get("source_ids") or [])
        if not source_id and tool and not sources and tool.get("source_id"):
            sources = {tool["source_id"]}
        return endpoint, sources or {"*"}

    def _has_install_conflict(self, host_id: str, tool_id: str = "", source_id: str = "") -> bool:
        endpoint, sources = self._install_scope(host_id, tool_id, source_id)
        for running in self._jobs.values():
            if running.status != "running":
                continue
            running_endpoint, running_sources = self._install_scope(running.host_id, running.tool_id, running.source_id)
            if endpoint == running_endpoint and ("*" in sources or "*" in running_sources or sources & running_sources):
                return True
        return False

    def restore(self) -> None:
        if self._restored:
            return
        self._restored = True
        try:
            items = json.loads(storage.get_setting(self._KEY, "[]"))
        except (TypeError, ValueError):
            items = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            if item.get("status") == "running":
                item["status"] = "failed"
                item["error"] = "服务重启，安装任务已中断"
                item["logs"] = list(item.get("logs") or []) + ["[服务重启] 安装任务已中断，可重新执行安装"]
                item["steps"] = [
                    {**step, "status": "failed", "finished_at": time.time()}
                    if step.get("status") == "running" else step
                    for step in item.get("steps") or []
                ]
            job = InstallJob(
                id=item["id"], host_id=item.get("host_id", ""), tool_id=item.get("tool_id") or "", source_id=item.get("source_id") or "", status=item.get("status", "failed"),
                tool_name=item.get("tool_name") or "", source_name=item.get("source_name") or "", failed_step=item.get("failed_step") or "",
                progress=int(item.get("progress") or 0), logs=list(item.get("logs") or []),
                steps=list(item.get("steps") or []), current_step=item.get("current_step") or "",
                tools=dict(item.get("tools") or {}), error=item.get("error") or "",
                created_at=float(item.get("created_at") or 0), updated_at=float(item.get("updated_at") or 0),
            )
            self._jobs[job.id] = job
            if item.get("error") == "服务重启，安装任务已中断":
                host = stress_hosts.get_host(job.host_id)
                if host and host.get("task_status") == "安装工具中":
                    stress_hosts.update_task_status(job.host_id, "安装失败")
                    stress_hosts.update_status(job.host_id, "disconnected", item["error"])
        with self._lock:
            self._persist()

    def start(self, host_id: str, tool_id: str = "", source_id: str = "") -> str:
        if not stress_hosts.get_host(host_id):
            raise KeyError("主机不存在")
        if tool_id and not stress_tools.get_tool_internal(tool_id):
            raise KeyError("工具不存在")
        job = InstallJob(id=uuid.uuid4().hex[:12], host_id=host_id, tool_id=tool_id, source_id=source_id)
        host = stress_hosts.get_host(host_id) or {}
        selected = stress_tools.get_tool_internal(tool_id or host.get("tool") or "") or {}
        job.tool_name = str(selected.get("name") or "压力测试工具")
        selected_source = source_id or selected.get("source_id") or ""
        job.source_name = str((stress_sources.get_source(selected_source) or {}).get("name") or "") if selected_source else ""
        with self._lock:
            if self._has_install_conflict(host_id, tool_id, source_id):
                raise ValueError("该主机的同一源码工具已有安装进程，请等待完成")
            self._jobs[job.id] = job
            self._persist()
        stress_hosts.update_task_status(host_id, "安装工具中")
        operation_logs.record("INSTALL", f"host:{host_id}", 202, 0, f"安装任务已启动：{job.id}")
        threading.Thread(target=self._execute, args=(job,), daemon=True).start()
        return job.id

    def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or job.status != "running":
            return False
        job.stop_event.set()
        host = stress_hosts.get_host(job.host_id)
        if host:
            tool = stress_tools.get_tool_internal(job.tool_id) if job.tool_id else None
            source_id = job.source_id or (tool or {}).get("source_id") or ""
            pattern = f"[x]ibmc-stress-tools/source_{source_id}" if source_id else "[x]ibmc-stress-tools/source_"
            try:
                from .logpull.transports import SshTransport
                transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
                transport.connect()
                try:
                    command = (
                        f"for pgid in $(ps -eo pgid=,args= | awk '/{pattern}/ {{print $1}}' | sort -u); do "
                        f"kill -TERM -- -$pgid 2>/dev/null || true; done; sleep 1; "
                        f"for pgid in $(ps -eo pgid=,args= | awk '/{pattern}/ {{print $1}}' | sort -u); do "
                        f"kill -KILL -- -$pgid 2>/dev/null || true; done"
                    )
                    transport.run_privileged(command, timeout=30)
                finally:
                    transport.close()
            except Exception as exc:
                operation_logs.record("INSTALL", f"host:{job.host_id}", 500, 0, f"停止安装时清理远端失败：{exc}")
        job.status = "failed"
        job.error = "用户取消安装"
        if job.current_step:
            self._set_step(job, job.current_step, "failed")
        stress_hosts.update_task_status(job.host_id, "安装失败")
        operation_logs.record("INSTALL", f"host:{job.host_id}", 409, 0, "用户取消工具安装")
        self._log(job, "安装已由用户取消")
        return True

    def get(self, job_id: str) -> InstallJob | None:
        return self._jobs.get(job_id)

    def list(self, host_id: str = "") -> list[dict[str, Any]]:
        items = [job.summary() for job in self._jobs.values() if not host_id or job.host_id == host_id]
        return sorted(items, key=lambda item: item["created_at"], reverse=True)

    def _log(self, job: InstallJob, text: str, progress: int | None = None) -> None:
        with self._lock:
            job.logs.append(f"[{time.strftime('%H:%M:%S')}] {text}")
            if progress is not None:
                job.progress = progress
            job.updated_at = time.time()
            self._persist()

    def _set_step(self, job: InstallJob, key: str, status: str) -> None:
        with self._lock:
            if not job.steps:
                job.steps = [
                    {"key": step_key, "title": title, "status": "pending", "started_at": 0, "finished_at": 0}
                    for step_key, title in INSTALL_STEPS
                ]
            step = next((item for item in job.steps if item["key"] == key), None)
            if step is None:
                return
            now = time.time()
            if status == "running" and not step["started_at"]:
                step["started_at"] = now
            if status in ("done", "failed", "skipped"):
                step["finished_at"] = now
            step["status"] = status
            job.current_step = key if status == "running" else ""
            index = next(index for index, item in enumerate(job.steps) if item["key"] == key)
            if status == "running":
                job.progress = max(job.progress, round(index * 100 / len(job.steps)))
            elif status == "done":
                job.progress = max(job.progress, round((index + 1) * 100 / len(job.steps)))
            job.updated_at = now
            self._persist()

    def _on_step(self, job: InstallJob, key: str, status: str) -> None:
        self._set_step(job, key, status)

    def _execute(self, job: InstallJob) -> None:
        from .logpull.transports import SshTransport, WinrmTransport

        started_at = time.time()
        host = stress_hosts.get_host(job.host_id)
        if not host:
            job.status = "failed"
            job.error = "主机不存在"
            operation_logs.record("INSTALL", f"host:{job.host_id}", 404, 0, job.error)
            return
        transport = None
        try:
            self._set_step(job, "connect", "running")
            self._log(job, f"连接 {host['host']}:{host.get('port') or 22}", 5)
            if host.get("transport") == "winrm":
                transport = WinrmTransport(host["host"], host.get("port") or 5985, host["username"], host["password"], timeout=60)
            else:
                port = host.get("port") or 22
                self._log(job, f"检测 SSH 端口 {host['host']}:{port}", 8)
                try:
                    with socket.create_connection((host["host"], port), timeout=10):
                        pass
                except OSError as exc:
                    raise RuntimeError(f"SSH 端口不可达 {host['host']}:{port}：{exc}") from exc
                transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
            transport.connect()
            apply_detected_system(host, transport)
            self._set_step(job, "connect", "done")
            self._log(job, "连接成功，开始安装压力测试工具", 15)
            if transport.os_family == "windows":
                for key in ("environment", "dependencies", "workers", "source_prepare", "source_upload", "compile", "install_script", "publish", "custom_tools"):
                    self._set_step(job, key, "skipped")
                tools = {"windows_builtin": True, "installed_at": time.time()}
            else:
                tools = ensure_linux_tools(
                    transport,
                    lambda text: self._log(job, text),
                    lambda key, status: self._on_step(job, key, status),
                )
                if job.stop_event.is_set():
                    raise RuntimeError("用户取消安装")
                tool_id = host.get("tool") or ""
                custom = stress_tools.get_tool(tool_id) if tool_id else None
                deployed_sources: dict[str, dict[str, Any]] = {}
                specific = stress_tools.get_tool_internal(job.tool_id) if job.tool_id else None
                if specific:
                    has_asset = any(specific.get(key) for key in ("source_id", "source_ids", "source_path", "source_text", "binary_path"))
                    candidates = stress_tools.tool_source_variants(specific) if has_asset else []
                    if job.source_id:
                        candidates = [candidate for candidate in candidates if candidate.get("source_id") == job.source_id]
                else:
                    candidates = stress_tools.tool_source_variants(custom) if custom and not custom.get("builtin_tool") else resolve_host_tools(host)
                if candidates:
                    self._set_step(job, "custom_tools", "running")
                else:
                    for key in ("custom_tools", "source_prepare", "source_upload", "compile", "install_script", "publish"):
                        self._set_step(job, key, "skipped")

                def deploy(candidate: dict[str, Any]) -> dict[str, Any]:
                    source_id = candidate.get("source_id") or ""
                    if source_id and source_id in deployed_sources:
                        self._log(job, f"复用已编译源码：{candidate['name']}")
                        return {**deployed_sources[source_id], "custom_tool": candidate, "custom_command": candidate["command"]}
                    internal = stress_tools.get_tool_internal(candidate["id"]) or candidate
                    internal = {**internal, "source_id": source_id, "source_ids": candidate.get("source_ids") or []}
                    internal = stress_tools._with_source_profile(internal)
                    deployed = manager._deploy_custom_tool(
                        transport, internal,
                        lambda text: self._log(job, text),
                        lambda key, status: self._on_step(job, key, status),
                    )
                    if job.stop_event.is_set():
                        raise RuntimeError("用户取消安装")
                    if source_id:
                        deployed_sources[source_id] = deployed
                    return deployed

                if job.tool_id and candidates:
                    self._log(job, f"安装指定工具：{specific['name']}", 75)
                    for candidate in candidates:
                        deployed = deploy(candidate)
                        if job.stop_event.is_set():
                            raise RuntimeError("用户取消安装")
                        for kind in candidate.get("kinds") or []:
                            tools.setdefault("custom_by_kind", {})[kind] = deployed
                elif custom and not custom.get("builtin_tool"):
                    self._log(job, f"安装关联工具：{custom['name']}", 75)
                    for index, candidate in enumerate(candidates):
                        deployed = deploy(candidate)
                        if index == 0:
                            tools.update(deployed)
                        for kind in candidate.get("kinds") or []:
                            tools.setdefault("custom_by_kind", {})[kind] = deployed
                else:
                    for candidate in candidates:
                        self._log(job, f"按测试类型安装源码工具：{candidate['name']}", 75)
                        deployed = deploy(candidate)
                        if job.stop_event.is_set():
                            raise RuntimeError("用户取消安装")
                        for kind in candidate.get("kinds") or []:
                            tools.setdefault("custom_by_kind", {})[kind] = deployed
                if candidates:
                    self._set_step(job, "custom_tools", "done")
            if job.stop_event.is_set():
                raise RuntimeError("用户取消安装")
            self._set_step(job, "verify", "running")
            custom_tools = list((tools.get("custom_by_kind") or {}).values())
            if tools.get("custom_path"):
                custom_tools.append(tools)
            for deployed in custom_tools:
                check = transport.run(f"test -x {shlex.quote(deployed['custom_path'])}", timeout=15)
                if check.exit_code != 0:
                    raise RuntimeError(f"工具安装校验失败：{deployed['custom_tool']['name']} 不可执行")
            self._set_step(job, "verify", "done")
            if job.stop_event.is_set():
                raise RuntimeError("用户取消安装")
            stress_hosts.update_status(job.host_id, "connected", "压力测试工具已就绪", tools)
            job.tools = tools
            job.progress = 100
            stress_hosts.update_task_status(job.host_id, "已就绪")
            operation_logs.record("INSTALL", f"host:{job.host_id}", 200, int((time.time() - started_at) * 1000), "压力测试工具安装完成")
            self._log(job, "压力测试工具安装完成", 100)
            job.status = "done"
        except Exception as exc:
            job.error = str(exc)
            job.failed_step = job.current_step or next(
                (step.get("key") for step in job.steps if step.get("status") == "running"), ""
            )
            for step in job.steps:
                if step.get("status") == "running":
                    step["status"] = "failed"
                    step["finished_at"] = time.time()
                    step["error"] = str(exc)
            if job.current_step:
                self._set_step(job, job.current_step, "failed")
            stress_hosts.update_task_status(job.host_id, "安装失败")
            operation_logs.record("INSTALL", f"host:{job.host_id}", 500, int((time.time() - started_at) * 1000), f"压力测试工具安装失败：{exc}")
            stress_hosts.update_status(job.host_id, "disconnected", str(exc))
            self._log(job, f"安装失败：{exc}")
            job.status = "failed"
        finally:
            if transport:
                transport.close()
            with self._lock:
                job.updated_at = time.time()
                self._persist()


install_manager = InstallManager()
