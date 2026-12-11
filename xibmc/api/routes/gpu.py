"""GPU 驱动安装路由。

提供 Linux 主机 SSH 登录后自动安装 NVIDIA GPU 驱动的能力。
参考项目：D:\\xiaowen_1448\\gpu-install-linux
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ... import config, storage
from ...gpu_install import (
    GpuHost,
    GpuInstaller,
    InstallResult,
    STEPS,
    OS_STEP_RULES,
    detect_os_family,
)

router = APIRouter(prefix="/gpu", tags=["gpu"])

# GPU 驱动文件目录
GPU_DRIVER_DIR = config.DATA_DIR / "gpu_drivers"
GPU_DRIVER_DIR.mkdir(parents=True, exist_ok=True)

# 全局安装任务状态（简易内存版，后续可迁移到任务编排）
_install_state: dict[str, Any] = {
    "running": False,
    "step": "",
    "logs": [],
    "results": [],
    "started_at": None,
    "finished": False,
}
_state_lock = threading.Lock()


# OS 家族标签（与前端展示对应）
OS_FAMILY_LABELS = {
    "auto": "自动探测",
    "rhel": "RHEL 系（RHEL/CentOS/Rocky/Alma/openEuler）",
    "debian": "Debian 系（Debian/Ubuntu）",
    "suse": "SUSE",
    "domestic": "国产（麒麟/UOS）",
    "generic": "通用（自动识别包管理器）",
}


class GpuHostIn(BaseModel):
    host: str
    username: str = "root"
    password: str = ""
    port: int = 22
    os_family: str = "auto"  # auto / rhel / debian / suse / domestic / generic


class ReconRequest(GpuHostIn):
    pass


class ProbeRequest(GpuHostIn):
    pass


class SshTestRequest(GpuHostIn):
    pass


class InstallRequest(GpuHostIn):
    driver_path: str = ""  # 本地驱动文件路径或驱动目录中的文件名
    skip: list[str] = []   # 跳过的步骤


class StepRequest(GpuHostIn):
    step: str
    driver_path: str = ""


class CredentialIn(BaseModel):
    name: str
    host: str
    port: int = 22
    username: str = "root"
    password: str = ""
    os_family: str = "auto"


class CredentialUpdate(BaseModel):
    name: str | None = None
    host: str | None = None
    port: int | None = None
    username: str | None = None
    password: str | None = None
    os_family: str | None = None


def _make_host(req: GpuHostIn) -> GpuHost:
    return GpuHost(host=req.host, username=req.username, password=req.password, port=req.port)


def _log_collector() -> tuple[list[str], Any]:
    """创建日志收集器，返回 (logs列表, log函数)。"""
    logs: list[str] = []

    def log(msg: str) -> None:
        logs.append(msg)
        with _state_lock:
            _install_state["logs"] = list(logs)

    return logs, log


@router.get("/steps")
async def list_steps() -> dict[str, Any]:
    """获取安装步骤列表及各 OS 家族的步骤规则摘要。"""
    return {
        "steps": [{"key": k, "label": v} for k, v in STEPS],
        "os_families": [{"key": k, "label": v} for k, v in OS_FAMILY_LABELS.items()],
    }


@router.get("/os-step-rules")
async def os_step_rules() -> dict[str, Any]:
    """返回各 OS 家族的步骤规则（哪些步骤有专用命令）。"""
    rules: dict[str, Any] = {}
    for fam, step_rules in OS_STEP_RULES.items():
        rules[fam] = {
            "label": OS_FAMILY_LABELS.get(fam, fam),
            "custom_steps": [k for k, v in step_rules.items() if v],
        }
    return {"rules": rules, "families": OS_FAMILY_LABELS}


@router.get("/drivers")
async def list_drivers() -> dict[str, Any]:
    """列出 GPU 驱动目录中的可用驱动文件。"""
    files = []
    for f in sorted(GPU_DRIVER_DIR.iterdir()):
        if f.is_file() and f.suffix == ".run":
            files.append({"name": f.name, "size_mb": round(f.stat().st_size / 1024 / 1024, 1)})
    return {"dir": str(GPU_DRIVER_DIR), "drivers": files}


# ------------------------------ SSH 连接测试 ------------------------------

@router.post("/ssh-test")
async def gpu_ssh_test(req: SshTestRequest) -> dict[str, Any]:
    """测试 SSH 连接与认证（只读，不修改目标主机）。"""
    logs, log_fn = _log_collector()
    host = _make_host(req)
    try:
        installer = GpuInstaller(host, log=log_fn, os_family=req.os_family)
        result = installer.test_connection()
        return {
            "ok": result.ok,
            "step": result.step,
            "output": result.output,
            "error": result.error,
            "logs": logs,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "step": "test", "logs": logs, "error": f"{exc.__class__.__name__}: {exc}"}


# ------------------------------ 系统探测 ------------------------------

@router.post("/probe")
async def gpu_probe(req: ProbeRequest) -> dict[str, Any]:
    """探测目标主机：OS 家族、包管理器、GPU、驱动状态等。"""
    logs, log_fn = _log_collector()
    host = _make_host(req)
    try:
        installer = GpuInstaller(host, log=log_fn, os_family=req.os_family)
        result = installer.probe()
        info = {}
        if result.ok and result.output:
            try:
                import json
                info = json.loads(result.output)
            except Exception:
                info = {"raw": result.output}
        return {
            "ok": result.ok,
            "step": result.step,
            "info": info,
            "os_family": installer.os_family,
            "error": result.error,
            "logs": logs,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "step": "probe", "logs": logs, "error": f"{exc.__class__.__name__}: {exc}"}


@router.post("/recon")
async def gpu_recon(req: ReconRequest) -> dict[str, Any]:
    """对目标主机执行侦察（系统/显卡/依赖）。"""
    logs, log_fn = _log_collector()
    host = _make_host(req)
    try:
        installer = GpuInstaller(host, log=log_fn, os_family=req.os_family)
        result = installer.recon()
        return {
            "ok": result.ok,
            "step": result.step,
            "os_family": installer.os_family,
            "logs": logs,
            "error": result.error,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "step": "recon", "logs": logs, "error": f"{exc.__class__.__name__}: {exc}"}


@router.post("/step/{step}")
async def gpu_step(req: StepRequest, step: str) -> dict[str, Any]:
    """执行单个安装步骤。"""
    valid_steps = [s[0] for s in STEPS]
    if step not in valid_steps:
        raise HTTPException(status_code=400, detail=f"无效步骤: {step}，可选: {valid_steps}")
    logs, log_fn = _log_collector()
    host = _make_host(req)
    driver_path = req.driver_path
    # 如果只给了文件名，拼接驱动目录
    if driver_path and not os.path.isabs(driver_path) and "/" not in driver_path and "\\" not in driver_path:
        candidate = GPU_DRIVER_DIR / driver_path
        if candidate.is_file():
            driver_path = str(candidate)
    try:
        installer = GpuInstaller(host, driver_path=driver_path, log=log_fn, os_family=req.os_family)
        method_name = step if step != "blacklist" else "blacklist_nouveau"
        method = getattr(installer, method_name)
        result: InstallResult = method()
        return {
            "ok": result.ok,
            "step": result.step,
            "output": result.output,
            "os_family": installer.os_family,
            "error": result.error,
            "logs": logs,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "step": step, "logs": logs, "error": f"{exc.__class__.__name__}: {exc}"}


@router.post("/install")
async def gpu_install(req: InstallRequest) -> dict[str, Any]:
    """启动完整 GPU 驱动安装流程（后台执行，通过 /status 查询进度）。"""
    with _state_lock:
        if _install_state["running"]:
            return {"ok": False, "error": "已有安装任务正在运行"}
        _install_state["running"] = True
        _install_state["step"] = "pending"
        _install_state["logs"] = []
        _install_state["results"] = []
        _install_state["started_at"] = time.time()
        _install_state["finished"] = False

    def _run() -> None:
        host = _make_host(req)
        driver_path = req.driver_path
        if driver_path and not os.path.isabs(driver_path) and "/" not in driver_path and "\\" not in driver_path:
            candidate = GPU_DRIVER_DIR / driver_path
            if candidate.is_file():
                driver_path = str(candidate)

        def log_fn(msg: str) -> None:
            with _state_lock:
                _install_state["logs"].append(msg)

        installer = GpuInstaller(host, driver_path=driver_path, log=log_fn, os_family=req.os_family)
        try:
            results = installer.run_all(skip=req.skip)
            with _state_lock:
                _install_state["results"] = [
                    {"step": r.step, "ok": r.ok, "error": r.error} for r in results
                ]
                _install_state["finished"] = True
        except Exception as exc:  # noqa: BLE001
            with _state_lock:
                _install_state["logs"].append(f"[FATAL] {exc.__class__.__name__}: {exc}")
                _install_state["finished"] = True
        finally:
            with _state_lock:
                _install_state["running"] = False

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "message": "安装任务已启动", "status_url": "/api/gpu/status"}


@router.get("/status")
async def gpu_status() -> dict[str, Any]:
    """查询当前安装任务状态与日志。"""
    with _state_lock:
        return {
            "running": _install_state["running"],
            "step": _install_state["step"],
            "finished": _install_state["finished"],
            "started_at": _install_state["started_at"],
            "logs": _install_state["logs"],
            "results": _install_state["results"],
        }


# ------------------------------ SSH 凭据管理（加密保存） ------------------------------

@router.get("/credentials")
async def list_credentials() -> dict[str, Any]:
    """列出已保存的 SSH 凭据（不含密码明文）。"""
    return {"credentials": storage.list_gpu_credentials()}


@router.post("/credentials")
async def create_credential(payload: CredentialIn) -> dict[str, Any]:
    """保存一条 SSH 凭据（密码加密存储）。"""
    data = payload.model_dump()
    cred = storage.add_gpu_credential(data)
    return {"ok": True, "credential": cred}


@router.put("/credentials/{cred_id}")
async def update_credential(cred_id: str, payload: CredentialUpdate) -> dict[str, Any]:
    """更新一条 SSH 凭据。"""
    data = {k: v for k, v in payload.model_dump().items() if v is not None}
    cred = storage.update_gpu_credential(cred_id, data)
    if not cred:
        raise HTTPException(status_code=404, detail="凭据不存在")
    cred.pop("password", None)
    return {"ok": True, "credential": cred}


@router.delete("/credentials/{cred_id}")
async def delete_credential(cred_id: str) -> dict[str, Any]:
    """删除一条 SSH 凭据。"""
    ok = storage.delete_gpu_credential(cred_id)
    if not ok:
        raise HTTPException(status_code=404, detail="凭据不存在")
    return {"ok": True}


@router.get("/credentials/{cred_id}")
async def get_credential(cred_id: str) -> dict[str, Any]:
    """获取单条凭据（含解密后的密码，用于回填表单）。"""
    cred = storage.get_gpu_credential(cred_id)
    if not cred:
        raise HTTPException(status_code=404, detail="凭据不存在")
    return {"credential": cred}
