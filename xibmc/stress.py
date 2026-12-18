"""压力测试参数与客户端负载；统一任务调度由 ``stress_runtime`` 负责。"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from . import config

STRESS_OS = ("windows", "linux")
STRESS_MODES = ("local", "remote")
CPU_KINDS = ("cpu", "x86cpu", "armcpu")
STRESS_KINDS = (*CPU_KINDS, "memory", "disk", "gpu")
CPU_METHODS = ("all", "int32", "int64", "float", "matrix")
VM_METHODS = ("all", "write", "read", "copy")
_DEFAULT_GPU_LOCAL_NAMES = ("gpu_burn", "gpu_burn.exe")


@dataclass
class StressParams:
    os: str = "linux"
    mode: str = "local"
    kind: str = "cpu"
    duration_min: int = 10
    cpu_duration_min: int = 10
    memory_duration_min: int = 10
    host: str = ""
    port: int = 0
    username: str = ""
    password: str = ""
    workers: int = 0
    cpu_percent: int = 100
    cpu_method: str = "all"
    mem_mb: int = 0
    mem_percent: int = 25
    vm_bytes: str = "4G"
    vm_method: str = "all"
    gpu_index: int = 0
    exe_path: str = ""
    disk_options: dict[str, Any] = field(default_factory=dict)

    def normalized(self) -> "StressParams":
        params = StressParams(**self.__dict__)
        params.os = params.os if params.os in STRESS_OS else "linux"
        params.mode = params.mode if params.mode in STRESS_MODES else "local"
        params.kind = params.kind if params.kind in STRESS_KINDS else "cpu"
        params.duration_min = max(1, min(7 * 24 * 60, int(params.duration_min or 10)))
        params.cpu_duration_min = max(1, min(10080, int(params.cpu_duration_min or params.duration_min)))
        params.memory_duration_min = max(1, min(10080, int(params.memory_duration_min or params.duration_min)))
        params.cpu_percent = max(1, min(100, int(params.cpu_percent or 100)))
        params.cpu_method = params.cpu_method if params.cpu_method in CPU_METHODS else "all"
        params.vm_method = params.vm_method if params.vm_method in VM_METHODS else "all"
        params.mem_percent = max(1, min(99, int(params.mem_percent or 25)))
        params.mem_mb = max(0, int(params.mem_mb or 0))
        params.workers = max(0, int(params.workers or 0))
        params.gpu_index = max(0, int(params.gpu_index or 0))
        params.disk_options = dict(self.disk_options or {})
        params.port = max(0, int(params.port or 0))
        params.vm_bytes = (params.vm_bytes or "4G").strip() or "4G"
        return params


def _log(run: Any, text: str) -> None:
    run.logs.append(f"[{time.strftime('%H:%M:%S')}] {text}")


def _local_cpu_count() -> int:
    return os.cpu_count() or 1


def _find_local_gpu_burn(exe_path: str = "") -> str:
    if exe_path and os.path.isfile(exe_path):
        return exe_path
    tools_dir = config.DATA_DIR / "tools"
    for name in _DEFAULT_GPU_LOCAL_NAMES:
        for candidate in (str(tools_dir / name), name):
            if os.path.isfile(candidate):
                return candidate
    return shutil.which("gpu_burn") or shutil.which("gpu_burn.exe") or ""


def _run_local_cpu(params: StressParams, run: Any) -> dict[str, Any]:
    workers = params.workers or _local_cpu_count()
    duration = params.duration_min * 60
    duty = max(0.01, min(1.0, params.cpu_percent / 100.0))
    deadline = time.monotonic() + duration
    counters = [0] * workers
    errors: list[str] = []

    def worker(index: int) -> None:
        slice_seconds = 0.05
        try:
            while not run.stop_event.is_set() and time.monotonic() < deadline:
                busy_end = time.monotonic() + slice_seconds * duty
                count = 0
                while time.monotonic() < busy_end:
                    count += 1
                counters[index] += count
                if duty < 1.0:
                    run.stop_event.wait(slice_seconds * (1.0 - duty))
        except Exception as exc:
            errors.append(f"worker-{index}: {exc}")

    threads = [threading.Thread(target=worker, args=(index,), daemon=True) for index in range(workers)]
    for thread in threads:
        thread.start()
    _log(run, f"CPU 压力测试启动：{workers} 线程，目标占用 {params.cpu_percent}%，时长 {params.duration_min} 分钟")
    for thread in threads:
        thread.join(timeout=max(1, duration + 5))
    total = sum(counters)
    _log(run, f"CPU 压力测试结束：累计循环 {total:,} 次")
    return {"workers": workers, "iterations": total, "duration_sec": duration, "errors": errors}


def _total_memory_bytes() -> int:
    try:
        import psutil
        return int(psutil.virtual_memory().total)
    except Exception:
        return 2 * 1024 * 1024 * 1024


def _run_local_memory(params: StressParams, run: Any) -> dict[str, Any]:
    duration = params.duration_min * 60
    total_bytes = _total_memory_bytes()
    target_bytes = params.mem_mb * 1024 * 1024 if params.mem_mb else int(total_bytes * params.mem_percent / 100)
    target_bytes = min(target_bytes, max(total_bytes - 256 * 1024 * 1024, 64 * 1024 * 1024))
    block_bytes = 32 * 1024 * 1024
    deadline = time.monotonic() + duration
    blocks: list[bytearray] = []
    allocated = 0
    verified = 0
    errors = 0

    _log(run, f"内存压力测试启动：目标 {target_bytes // (1024 * 1024)} MB，时长 {params.duration_min} 分钟")
    while not run.stop_event.is_set() and time.monotonic() < deadline:
        try:
            block = bytearray(block_bytes)
            for index in range(0, block_bytes, 4096):
                block[index] = 0xAA
                block[index + 1] = 0x55
            blocks.append(block)
            allocated += block_bytes
            verified += block_bytes
            errors += sum(1 for index in range(0, block_bytes, 4096) if block[index] != 0xAA or block[index + 1] != 0x55)
            if allocated >= target_bytes:
                _log(run, f"已达目标内存 {allocated // (1024 * 1024)} MB，循环复检中…")
                while blocks and not run.stop_event.is_set() and time.monotonic() < deadline:
                    for item in blocks:
                        errors += sum(1 for index in range(0, len(item), 4096) if item[index] != 0xAA or item[index + 1] != 0x55)
                        verified += len(item)
        except MemoryError:
            _log(run, "内存分配失败（MemoryError），停止扩容并复检已分配块")
            break
    _log(run, f"内存压力测试结束：分配 {allocated // (1024 * 1024)} MB，复检 {verified // (1024 * 1024)} MB，错误 {errors} 处")
    return {"allocated_mb": allocated // (1024 * 1024), "verified_mb": verified // (1024 * 1024), "errors": errors, "duration_sec": duration}


def _run_local_gpu(params: StressParams, run: Any) -> dict[str, Any]:
    executable = _find_local_gpu_burn(params.exe_path)
    if not executable:
        raise RuntimeError("未找到本机 gpu_burn。请将 gpu_burn 放到 data/tools/ 目录，或在参数中指定完整路径")
    duration = params.duration_min * 60
    command = [executable, "-d", str(duration)]
    _log(run, f"GPU 压力测试启动：{' '.join(command)}")
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    try:
        while True:
            line = process.stdout.readline() if process.stdout else ""
            if not line:
                if process.poll() is not None:
                    break
                time.sleep(0.2)
                continue
            _log(run, line.rstrip())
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
    _log(run, f"GPU 压力测试结束，退出码 {process.returncode}")
    return {"exe": executable, "exit_code": process.returncode, "duration_sec": duration}


def build_windows_remote_command(params: StressParams) -> str:
    duration = params.duration_min * 60
    if params.kind in CPU_KINDS:
        workers = params.workers or "$env:NUMBER_OF_PROCESSORS"
        return (
            "$jobs = 1..{w} | ForEach-Object {{ Start-Job -ScriptBlock {{ "
            "param([DateTime]$end) while ((Get-Date) -lt $end) {{ }} }} "
            "-ArgumentList (Get-Date).AddSeconds({d}) }}; "
            "Wait-Job $jobs | Out-Null; Receive-Job $jobs | Out-Null; Remove-Job $jobs"
        ).format(w=workers, d=duration)
    if params.kind == "memory":
        target_mb = params.mem_mb or 4096
        return (
            "$end = (Get-Date).AddSeconds({d}); $targetMb = {mb}; $blockMb = 32; "
            "$blocks = @(); $errors = 0; "
            "while ((Get-Date) -lt $end) {{ "
            "$b = New-Object byte[] ($blockMb * 1MB); "
            "for ($i = 0; $i -lt $b.Length; $i++) {{ $b[$i] = [byte]($i % 251) }}; "
            "for ($i = 0; $i -lt $b.Length; $i++) {{ if ($b[$i] -ne [byte]($i % 251)) {{ $errors++ }} }}; "
            "$blocks += $b; if (($blocks.Count * $blockMb) -ge $targetMb) {{ $blocks = @() }} }}; "
            "Write-Output \\\"memory stress done, verify_errors=$errors\\\""
        ).format(d=duration, mb=target_mb)
    executable = params.exe_path or "gpu_burn.exe"
    return f"& '{executable}' -d {duration}"
