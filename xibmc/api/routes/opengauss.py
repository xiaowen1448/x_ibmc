"""openGauss 数据库安装接口。"""

from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ... import crypto, storage
from ...opengauss_install import (
    VERSIONS,
    OpenGaussHost,
    OpenGaussInstaller,
    render_install_script,
    validate_hostname,
    validate_password,
    validate_version,
)

router = APIRouter(prefix="/opengauss", tags=["opengauss"])

_LOCK = threading.RLock()
_LIVE: dict[str, dict[str, Any]] = {}
_THREADS: set[threading.Thread] = set()


class HostIn(BaseModel):
    host: str = ""
    port: int = Field(default=22, ge=1, le=65535)
    username: str = "root"
    password: str = ""
    credential_id: str = ""


class InstallIn(HostIn):
    version: str
    db_password: str
    hostname: str = ""


def _resolve_host(payload: HostIn) -> tuple[OpenGaussHost, str]:
    credential_id = payload.credential_id.strip()
    host = payload.host.strip()
    username = payload.username.strip() or "root"
    password = payload.password
    if credential_id:
        credential = storage.get_gpu_credential(credential_id)
        if not credential:
            raise HTTPException(status_code=404, detail="SSH 凭据不存在")
        host = host or credential["host"]
        if not payload.username or payload.username == "root":
            username = credential.get("username") or "root"
        password = credential.get("password") or ""
    if not host:
        raise HTTPException(status_code=400, detail="请填写目标主机或选择 SSH 凭据")
    return OpenGaussHost(host=host, username=username, password=password, port=payload.port), credential_id


def _append_log(task_id: str, message: str) -> None:
    with _LOCK:
        state = _LIVE.get(task_id)
        if state is not None:
            state["logs"].append(message)
            if len(state["logs"]) > 5000:
                del state["logs"][:1000]


def _execute(task_id: str, host: OpenGaussHost, version: str, db_password: str, hostname: str) -> None:
    installer: OpenGaussInstaller | None = None
    with _LOCK:
        _LIVE[task_id] = {"logs": [], "installer": None}
    try:
        storage.update_task(task_id, status="running", progress=5, message="正在连接 SSH")
        installer = OpenGaussInstaller(host, log=lambda line: _append_log(task_id, line))
        with _LOCK:
            _LIVE[task_id]["installer"] = installer
        connection = installer.test_connection()
        if not connection.get("ok"):
            raise RuntimeError(connection.get("error") or "SSH 连接失败")

        storage.update_task(task_id, progress=12, message="正在探测目标系统")
        probe = installer.probe()
        if not probe.get("supported"):
            raise RuntimeError(probe.get("error") or "目标系统不受支持")

        storage.update_task(
            task_id,
            progress=20,
            message=f"开始安装 openGauss {version}",
            result={"probe": probe},
        )
        script = render_install_script(version, db_password, hostname)
        code = installer.install(script)
        if code != 0:
            raise RuntimeError(f"安装脚本退出码: {code}")

        with _LOCK:
            logs = list(_LIVE[task_id]["logs"])
        storage.update_task(
            task_id,
            status="success",
            progress=100,
            message="openGauss 安装完成",
            result={"probe": probe, "logs": logs, "version": version, "port": 15400},
        )
    except Exception as exc:
        with _LOCK:
            logs = list(_LIVE.get(task_id, {}).get("logs", []))
        logs.append(f"[ERROR] {exc}")
        storage.update_task(
            task_id,
            status="failed",
            message=str(exc),
            result={"logs": logs, "version": version},
        )
    finally:
        if installer:
            installer.close()
        with _LOCK:
            _LIVE.pop(task_id, None)


def _spawn(task_id: str, host: OpenGaussHost, version: str, db_password: str, hostname: str) -> None:
    thread = threading.Thread(
        target=_execute,
        args=(task_id, host, version, db_password, hostname),
        daemon=True,
        name=f"opengauss-{task_id[:8]}",
    )
    with _LOCK:
        _THREADS.add(thread)
    thread.start()


def _decrypt_task_params(task: dict[str, Any]) -> tuple[OpenGaussHost, str, str, str]:
    params = task.get("params") or {}
    credential_id = str(params.get("credential_id") or "")
    password = crypto.decrypt(str(params.get("password_enc") or ""))
    if credential_id:
        credential = storage.get_gpu_credential(credential_id)
        if not credential:
            raise RuntimeError("任务关联的 SSH 凭据已删除")
        password = credential.get("password") or ""
    host = OpenGaussHost(
        host=str(params.get("host") or ""),
        username=str(params.get("username") or "root"),
        password=password,
        port=int(params.get("port") or 22),
    )
    version = validate_version(str(params.get("version") or ""))
    db_password = validate_password(crypto.decrypt(str(params.get("db_password_enc") or "")))
    hostname = validate_hostname(str(params.get("hostname") or ""))
    return host, version, db_password, hostname


def start_task(task_id: str) -> dict[str, Any]:
    task = storage.get_task(task_id)
    if not task:
        raise KeyError(task_id)
    if task.get("kind") != "opengauss_install":
        raise ValueError("不是 openGauss 安装任务")
    with _LOCK:
        if task_id in _LIVE:
            raise RuntimeError("任务正在运行")
        if _LIVE:
            raise RuntimeError("已有 openGauss 安装任务正在运行")
    host, version, db_password, hostname = _decrypt_task_params(task)
    storage.update_task(task_id, status="pending", progress=0, message="等待执行", result=None)
    _spawn(task_id, host, version, db_password, hostname)
    updated = storage.get_task(task_id)
    assert updated is not None
    return updated


def stop_task(task_id: str) -> dict[str, Any]:
    with _LOCK:
        state = _LIVE.get(task_id)
        if state and state.get("installer"):
            state["installer"].cancel()
    task = storage.get_task(task_id)
    if not task:
        raise KeyError(task_id)
    storage.update_task(task_id, status="failed", message="已断开 SSH，远端安装进程可能仍在运行")
    updated = storage.get_task(task_id)
    assert updated is not None
    return updated


@router.get("/meta")
async def meta() -> dict[str, Any]:
    return {
        "versions": VERSIONS,
        "requirements": {
            "os": "openEuler 20.03 / 22.03",
            "arch": ["x86_64", "aarch64"],
            "memory_mb": 8192,
            "disk_gb": 50,
            "port": 15400,
            "user": "omm",
        },
    }


@router.post("/ssh-test")
async def ssh_test(payload: HostIn) -> dict[str, Any]:
    host, _ = _resolve_host(payload)
    installer = OpenGaussInstaller(host)
    try:
        return installer.test_connection()
    except Exception as exc:
        return {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"}
    finally:
        installer.close()


@router.post("/probe")
async def probe(payload: HostIn) -> dict[str, Any]:
    host, _ = _resolve_host(payload)
    installer = OpenGaussInstaller(host)
    try:
        return installer.probe()
    except Exception as exc:
        return {"ok": False, "supported": False, "error": f"{exc.__class__.__name__}: {exc}"}
    finally:
        installer.close()


@router.post("/install")
async def install(payload: InstallIn) -> dict[str, Any]:
    try:
        version = validate_version(payload.version)
        db_password = validate_password(payload.db_password)
        hostname = validate_hostname(payload.hostname)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    host, credential_id = _resolve_host(payload)
    with _LOCK:
        if _LIVE:
            raise HTTPException(status_code=409, detail="已有 openGauss 安装任务正在运行")

    task = storage.add_task(
        kind="opengauss_install",
        targets=[host.host],
        params={
            "host": host.host,
            "port": host.port,
            "username": host.username,
            "credential_id": credential_id,
            "password_enc": crypto.encrypt(host.password) if not credential_id else "",
            "version": version,
            "hostname": hostname,
            "db_password_enc": crypto.encrypt(db_password),
        },
    )
    _spawn(task["id"], host, version, db_password, hostname)
    return {"ok": True, "task": task}


@router.get("/tasks")
async def list_tasks(limit: int = 100) -> dict[str, Any]:
    limit = max(1, min(limit, 500))
    return {"items": storage.list_tasks(limit=limit, kind="opengauss_install")}


@router.get("/tasks/{task_id}")
async def task_status(task_id: str) -> dict[str, Any]:
    task = storage.get_task(task_id)
    if not task or task.get("kind") != "opengauss_install":
        raise HTTPException(status_code=404, detail="安装任务不存在")
    with _LOCK:
        live = _LIVE.get(task_id)
        logs = list(live["logs"]) if live else list((task.get("result") or {}).get("logs") or [])
    return {"task": task, "logs": logs, "running": bool(live)}
