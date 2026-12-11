"""压力测试路由（/stress/*）。

CPU / 内存 / GPU 压力测试，支持客户端（本机）与远程（SSH / WinRM）两种方式，
核心逻辑见 ``xibmc/stress_runtime.py``。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ... import stress_hosts, stress_tasks
from ...stress_runtime import TOOL_LABELS, linux_command, manager as runtime_manager, parameter_summary
from ...stress_runtime import disconnect_host, login_host, normalize_request

router = APIRouter(prefix="/stress", tags=["stress"])


class StressHostIn(BaseModel):
    name: str = ""
    host: str
    port: int = 22
    username: str
    password: str | None = None
    os: str = "linux"
    transport: str = "ssh"
    note: str = ""


class RuntimeRunIn(BaseModel):
    mode: str = "remote"
    host_id: str = ""
    host: str = ""
    port: int = 0
    username: str = ""
    password: str = ""
    os: str = "linux"
    kinds: list[str] = []
    kind: str = "cpu"
    duration_min: int = 10
    percent: int = 99
    workers: int = 0
    cpu_percent: int = 0
    cpu_method: str = "all"
    mem_mb: int = 0
    mem_percent: int = 0
    vm_bytes: str = ""
    vm_method: str = "write"
    gpu_index: int = 0
    exe_path: str = ""
    tool: str = "auto"


class StressTaskIn(BaseModel):
    name: str
    mode: str = "remote"
    host_id: str = ""
    kinds: list[str] = []
    duration_min: int = 10
    percent: int = 99
    workers: int = 0
    cpu_method: str = "all"
    mem_mb: int = 0
    gpu_index: int = 0
    tool: str = "auto"
    exe_path: str = ""


@router.get("/hosts")
def list_hosts() -> dict[str, Any]:
    return {"hosts": stress_hosts.list_hosts()}


@router.post("/hosts")
def create_host(body: StressHostIn) -> dict[str, Any]:
    try:
        return {"ok": True, "host": stress_hosts.save_host(body.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/hosts/{host_id}")
def update_host(host_id: str, body: StressHostIn) -> dict[str, Any]:
    try:
        return {"ok": True, "host": stress_hosts.save_host(body.model_dump(), host_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/hosts/{host_id}")
def delete_host(host_id: str) -> dict[str, Any]:
    if not stress_hosts.delete_host(host_id):
        raise HTTPException(status_code=404, detail="主机不存在")
    return {"ok": True}


@router.post("/hosts/{host_id}/login")
def login(host_id: str) -> dict[str, Any]:
    try:
        return login_host(host_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="主机不存在") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/hosts/{host_id}/disconnect")
def disconnect(host_id: str) -> dict[str, Any]:
    try:
        return disconnect_host(host_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="主机不存在") from exc


@router.get("/tools")
def list_tools() -> dict[str, Any]:
    return {"tools": [{"value": key, "label": label} for key, label in TOOL_LABELS.items()]}


@router.post("/v2/preview")
def preview_runtime(body: RuntimeRunIn) -> dict[str, Any]:
    payload = body.model_dump()
    params = normalize_request(payload)
    kinds = [kind for kind in payload.get("kinds", []) if kind in ("cpu", "memory", "gpu")]
    if not kinds:
        raise HTTPException(status_code=400, detail="请至少选择一种测试类型")
    tools = {"cuda_driver": payload.get("tool") in ("auto", "cuda-driver"), "gpu_burn": True}
    try:
        return {
            "parameter_summary": parameter_summary(params, payload),
            "commands": {kind: linux_command(params, kind, tools, payload) for kind in kinds},
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/v2/run")
def start_runtime_run(body: RuntimeRunIn) -> dict[str, Any]:
    payload = body.model_dump()
    if payload["mode"] == "remote" and not payload.get("host_id") and not payload.get("host"):
        raise HTTPException(status_code=400, detail="远程测试必须选择主机")
    if not payload.get("kinds"):
        raise HTTPException(status_code=400, detail="请至少选择一种测试类型")
    try:
        return {"ok": True, "run_id": runtime_manager.start(payload)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/v2/runs")
def list_runtime_runs(limit: int = 50) -> dict[str, Any]:
    return {"runs": runtime_manager.list(limit=limit)}


@router.get("/v2/runs/{run_id}")
def get_runtime_run(run_id: str) -> dict[str, Any]:
    run = runtime_manager.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    detail = run.summary()
    detail["logs"] = run.logs[-1000:]
    detail["params"] = {**run.params.__dict__, "password": ""}
    return detail


@router.post("/v2/runs/{run_id}/stop")
def stop_runtime_run(run_id: str) -> dict[str, Any]:
    if not runtime_manager.stop(run_id):
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return {"ok": True}


@router.get("/tasks")
def list_tasks() -> dict[str, Any]:
    return {"tasks": stress_tasks.list_tasks()}


@router.post("/tasks")
def create_task(body: StressTaskIn) -> dict[str, Any]:
    try:
        return {"ok": True, "task": stress_tasks.save_task(body.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/tasks/{task_id}")
def edit_task(task_id: str, body: StressTaskIn) -> dict[str, Any]:
    if not stress_tasks.get_task(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    try:
        return {"ok": True, "task": stress_tasks.save_task(body.model_dump(), task_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/tasks/{task_id}")
def delete_task(task_id: str) -> dict[str, Any]:
    if not stress_tasks.delete_task(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"ok": True}


@router.post("/tasks/{task_id}/start")
def start_task(task_id: str) -> dict[str, Any]:
    task = stress_tasks.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    payload = {key: task.get(key) for key in (
        "mode", "host_id", "kinds", "duration_min", "percent", "workers",
        "cpu_method", "mem_mb", "gpu_index", "tool", "exe_path",
    )}
    payload["task_id"] = task_id
    try:
        run_id = runtime_manager.start(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "run_id": run_id}
