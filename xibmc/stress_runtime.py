"""统一压力测试运行时：主机档案、多类型并发、工具安装与实时指标。"""

from __future__ import annotations

import json
import glob
import os
import re
import shlex
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from . import stress_hosts, stress_tasks
from .stress import StressParams, _run_local_cpu, _run_local_gpu, _run_local_memory
from .stress_workers import GPU_WORKER, METRICS_WORKER

VALID_KINDS = ("cpu", "memory", "gpu")
TOOL_LABELS = {"auto": "自动选择", "stress-ng": "stress-ng", "gpu_burn": "gpu_burn", "cuda-driver": "CUDA Driver API"}


def normalize_request(payload: dict[str, Any]) -> StressParams:
    params = StressParams(**{key: value for key, value in payload.items() if key in StressParams.__dataclass_fields__})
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
    return params


def selected_kinds(params: StressParams, payload: dict[str, Any] | None = None) -> list[str]:
    kinds = (payload or {}).get("kinds") or []
    if isinstance(kinds, str):
        kinds = [kinds]
    selected = [kind for kind in kinds if kind in VALID_KINDS]
    return selected or (list(VALID_KINDS) if params.kind == "all" else [params.kind])


def parameter_summary(params: StressParams, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    kinds = selected_kinds(params, payload)
    tool = (payload or {}).get("tool") or "auto"
    summary: dict[str, Any] = {
        "duration_sec": params.duration_min * 60,
        "kinds": kinds,
        "cpu": {"percent": params.cpu_percent, "workers": params.workers or "auto", "method": params.cpu_method, "tool": "stress-ng"},
        "memory": {"percent": params.mem_percent, "size_mb": params.mem_mb or "auto", "tool": "stress-ng"},
        "gpu": {"memory_percent": params.mem_percent, "index": params.gpu_index or "all", "tool": tool, "exe_path": params.exe_path or "auto"},
    }
    return {key: value for key, value in summary.items() if key in kinds or key in ("duration_sec", "kinds")}


def local_metrics() -> dict[str, Any]:
    try:
        import psutil
        memory = psutil.virtual_memory()
        result = {
            "timestamp": time.time(),
            "cpu_percent": psutil.cpu_percent(interval=0.1),
            "memory_total_bytes": memory.total,
            "memory_used_bytes": memory.used,
            "memory_available_bytes": memory.available,
            "gpus": [],
        }
        gpus: list[dict[str, Any]] = []
        nvidia = shutil.which("nvidia-smi")
        if nvidia:
            try:
                output = subprocess.check_output([nvidia, "--query-gpu=index,utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"], timeout=3, text=True)
                for line in output.splitlines():
                    parts = [part.strip() for part in line.split(",")]
                    if len(parts) >= 5:
                        gpus.append({"index": int(parts[0]), "utilization": float(parts[1]), "memory_used_mb": float(parts[2]), "memory_total_mb": float(parts[3]), "temperature_c": float(parts[4])})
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
        return {"timestamp": time.time(), "cpu_percent": 0, "memory_total_bytes": 0, "memory_used_bytes": 0, "memory_available_bytes": 0, "gpus": []}


def _remote_metrics(transport: Any) -> dict[str, Any]:
    result = transport.run("python3 /tmp/xibmc-stress-tools/stress_metrics.py", timeout=15)
    if result.exit_code != 0:
        raise RuntimeError(result.stderr or "资源采样脚本执行失败")
    return json.loads(result.stdout.strip().splitlines()[-1])


def ensure_linux_tools(transport: Any) -> dict[str, Any]:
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
    for command in commands:
        result = transport.run_privileged(command, timeout=900) if privileged else transport.run(command, timeout=900)
        if result.exit_code != 0:
            raise RuntimeError(f"压力测试工具安装失败：{result.stderr or result.stdout}")
    transport.run("mkdir -p /tmp/xibmc-stress-tools", timeout=30)
    transport.put_text("/tmp/xibmc-stress-tools/gpu_stress_worker.py", GPU_WORKER)
    transport.put_text("/tmp/xibmc-stress-tools/stress_metrics.py", METRICS_WORKER)
    cuda = transport.run("find /usr/local -path '*/lib64/libcuda.so.1' -print -quit 2>/dev/null", timeout=20).stdout.strip()
    gpu_burn = transport.run("command -v gpu_burn || test -x ./gpu_burn", timeout=15).exit_code == 0
    return {
        "stress_ng": transport.run("command -v stress-ng", timeout=15).exit_code == 0,
        "python3": transport.run("command -v python3", timeout=15).exit_code == 0,
        "cuda_driver": bool(cuda),
        "cuda_library": cuda,
        "gpu_burn": gpu_burn,
        "metrics_worker": "/tmp/xibmc-stress-tools/stress_metrics.py",
    }


def login_host(host_id: str) -> dict[str, Any]:
    from .logpull.transports import SshTransport, WinrmTransport

    host = stress_hosts.get_host(host_id)
    if not host:
        raise KeyError("主机不存在")
    stress_hosts.update_status(host_id, "connecting", "正在连接并安装压力测试工具")
    transport = None
    try:
        if host.get("transport") == "winrm":
            transport = WinrmTransport(host["host"], host.get("port") or 5985, host["username"], host["password"], timeout=60)
        else:
            transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
        transport.connect()
        tools = ensure_linux_tools(transport) if transport.os_family != "windows" else {"windows_builtin": True}
        stress_hosts.update_status(host_id, "connected", "登录成功，压力测试工具已就绪", tools)
        return {"ok": True, "os_family": transport.os_family, "tools": tools, "host": stress_hosts.list_hosts()}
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


def linux_command(params: StressParams, kind: str, tools: dict[str, Any], payload: dict[str, Any]) -> str:
    duration = params.duration_min * 60
    workers = params.workers or "$(nproc)"
    if kind == "cpu":
        return f"stress-ng --cpu {workers} --cpu-load {params.cpu_percent} --cpu-method {params.cpu_method} --timeout {duration}s --metrics-brief --nice 19"
    if kind == "memory":
        size = f"{params.mem_mb}M" if params.mem_mb else f"{params.mem_percent}%"
        return f"stress-ng --vm 1 --vm-bytes {size} --vm-method write --timeout {duration}s --metrics-brief --nice 19"
    tool = payload.get("tool") or "auto"
    if tool == "stress-ng":
        raise ValueError("stress-ng 不支持 GPU 压测，请选择 auto、cuda-driver 或 gpu_burn")
    if tool == "gpu_burn" or (tool == "auto" and not tools.get("cuda_driver")):
        exe = params.exe_path or ("./gpu_burn" if tools.get("gpu_burn") else "gpu_burn")
        return f"{shlex.quote(exe)} -d {duration}"
    env = f"LD_LIBRARY_PATH={shlex.quote(os.path.dirname(tools.get('cuda_library') or ''))} " if tools.get("cuda_library") else ""
    return f"{env}python3 /tmp/xibmc-stress-tools/gpu_stress_worker.py --seconds {duration} --memory-percent {params.mem_percent} --gpu-index {params.gpu_index}"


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
    started_at: float = 0.0
    finished_at: float = 0.0
    stop_event: threading.Event = field(default_factory=threading.Event)
    stop_requested_at: float = 0.0
    stop_reason: str = ""
    thread: threading.Thread | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id, "host_id": self.host_id, "hostname": self.hostname,
            "mode": self.params.mode, "os": self.params.os, "kind": self.params.kind,
            "kinds": selected_kinds(self.params, self.payload), "host": self.params.host,
            "duration_min": self.params.duration_min, "status": self.status,
            "command": self.command, "started_at": self.started_at,
            "finished_at": self.finished_at, "result": self.result,
            "metrics": self.metrics[-120:] if self.metrics else [], "log_count": len(self.logs),
            "tool": self.payload.get("tool") or "auto",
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

    def start(self, payload: dict[str, Any]) -> str:
        params = normalize_request(payload)
        if "gpu" in selected_kinds(params, payload) and payload.get("tool") == "stress-ng":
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
            self._runs[run.id] = run
            self._order.append(run.id)
            if len(self._order) > 100:
                self._runs.pop(self._order.pop(0), None)
        if payload.get("task_id"):
            stress_tasks.update_run(payload["task_id"], run.id, "running")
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
        if not run:
            return False
        if not run.stop_event.is_set():
            run.stop_requested_at = time.time()
            run.stop_reason = "用户手动停止"
            self._log(run, "收到停止请求，正在终止压力测试进程")
        run.stop_event.set()
        return True

    def _log(self, run: RuntimeRun, text: str) -> None:
        run.logs.append(f"[{time.strftime('%H:%M:%S')}] {text}")
        if len(run.logs) > 5000:
            del run.logs[:-4000]

    def _execute(self, run: RuntimeRun) -> None:
        run.status, run.started_at = "running", time.time()
        try:
            if run.params.mode == "local":
                self._run_local(run)
            elif run.params.os == "windows":
                self._run_windows(run)
            else:
                self._run_remote_linux(run)
            run.status = "stopped" if run.stop_event.is_set() else "done"
            if run.status == "stopped":
                run.result.setdefault("stop", {
                    "requested_at": run.stop_requested_at,
                    "reason": run.stop_reason,
                    "finished_at": time.time(),
                })
        except Exception as exc:
            run.status = "failed"
            run.result = {"error": str(exc)}
            self._log(run, f"执行失败：{exc}")
        finally:
            run.finished_at = time.time()
            if run.payload.get("task_id"):
                stress_tasks.update_run(run.payload["task_id"], run.id, run.status)
            self._log(run, f"运行结束：{run.status}")

    def _run_local(self, run: RuntimeRun) -> None:
        results: dict[str, Any] = {}
        errors: list[str] = []

        def one(kind: str) -> None:
            try:
                self._log(run, f"启动 {kind.upper()} 压测")
                if kind == "cpu":
                    results[kind] = _run_local_cpu(run.params, run)  # type: ignore[arg-type]
                elif kind == "memory":
                    results[kind] = _run_local_memory(run.params, run)  # type: ignore[arg-type]
                else:
                    if run.payload.get("tool") != "gpu_burn" and not run.params.exe_path:
                        results[kind] = self._run_local_gpu_driver(run)
                    else:
                        results[kind] = _run_local_gpu(run.params, run)  # type: ignore[arg-type]
                item = results[kind]
                if item.get("errors") or item.get("exit_code", 0) != 0:
                    raise RuntimeError(f"{kind.upper()} 压测返回错误：{item}")
            except Exception as exc:
                errors.append(f"{kind}: {exc}")
                self._log(run, f"{kind.upper()} 压测失败：{exc}")

        sampler_stop = threading.Event()

        def sample() -> None:
            while not sampler_stop.wait(2):
                run.metrics.append(local_metrics())

        sampler = threading.Thread(target=sample, daemon=True)
        sampler.start()
        threads = [threading.Thread(target=one, args=(kind,)) for kind in selected_kinds(run.params, run.payload)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        sampler_stop.set()
        run.result = {"kinds": results, "errors": errors}
        if errors:
            raise RuntimeError("；".join(errors))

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

    def _run_remote_linux(self, run: RuntimeRun) -> None:
        from .logpull.transports import SshTransport

        transport = SshTransport(run.params.host, run.params.port or 22, run.params.username, run.params.password, timeout=30)
        transport.connect()
        base = f"/tmp/xibmc-stress-{run.id}"
        processes: list[int] = []
        try:
            self._log(run, f"SSH 已连接 {run.params.host}，检查并安装压力测试工具")
            tools = ensure_linux_tools(transport)
            if run.host_id:
                stress_hosts.update_status(run.host_id, "connected", "压力测试运行中", tools)
            transport.run_privileged(f"mkdir -p {base}", timeout=30)
            kinds = selected_kinds(run.params, run.payload)
            commands = {kind: linux_command(run.params, kind, tools, run.payload) for kind in kinds}
            run.command = "\n".join(f"[{kind}] {command}" for kind, command in commands.items())
            for kind, command in commands.items():
                script = f"{command} > {base}/{kind}.log 2>&1; echo $? > {base}/{kind}.rc"
                launch = transport.run_privileged(f"setsid sh -c {shlex.quote(script)} >/dev/null 2>&1 & echo $!", timeout=30)
                processes.append(int(launch.stdout.strip().splitlines()[-1]))
                self._log(run, f"已启动 {kind.upper()}：{command}")
            offsets = {kind: 0 for kind in kinds}
            while not run.stop_event.is_set():
                done = transport.run(f"ls {base}/*.rc 2>/dev/null | wc -l", timeout=15).stdout.strip()
                if done.isdigit() and int(done) >= len(kinds):
                    break
                try:
                    run.metrics.append(_remote_metrics(transport))
                except Exception as exc:
                    self._log(run, f"资源采样失败：{exc}")
                for kind in kinds:
                    result = transport.run(f"cat {base}/{kind}.log 2>/dev/null", timeout=15)
                    text = result.stdout or ""
                    previous = offsets[kind]
                    if len(text) > previous:
                        for line in text[previous:].splitlines():
                            if line.strip(): self._log(run, f"[{kind}] {line}")
                        offsets[kind] = len(text)
                run.stop_event.wait(2)
            if run.stop_event.is_set():
                for pid in processes:
                    transport.run_privileged(f"kill -TERM -{pid} 2>/dev/null || true", timeout=15)
            results = {}
            for kind in kinds:
                rc = transport.run(f"cat {base}/{kind}.rc 2>/dev/null", timeout=15).stdout.strip()
                log = transport.run(f"tail -n 80 {base}/{kind}.log 2>/dev/null", timeout=15).stdout
                results[kind] = {"exit_code": int(rc) if rc.isdigit() else -1, "log_tail": log[-8000:]}
            run.result = {"kinds": results, "tools": tools}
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
            run.result = {"kinds": results}
        finally:
            transport.close()


manager = RuntimeManager()
