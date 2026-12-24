"""压力测试路由（/stress/*）。

CPU / 内存 / GPU 压力测试，支持客户端（本机）与远程（SSH / WinRM）两种方式，
核心逻辑见 ``xibmc/stress_runtime.py``。
"""

from __future__ import annotations

import asyncio
import json
import time
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel

from ... import ascend_catalog, ascend_runfile_catalog, catalog_update_jobs, config, domestic_gpu_packages, domestic_gpu_profiles, gpu_profiles, operation_logs, stress_button_scripts, stress_hosts, stress_result_templates, stress_sources, stress_tasks, stress_tools
from ...stress_runtime import TOOL_LABELS, install_manager, linux_command, manager as runtime_manager, parameter_summary, resolve_host_tools, tool_installed_path
from ...stress_runtime import check_host_tools, check_tool_availability, cleanup_host_run, disconnect_host, get_host_metrics, login_host, normalize_request, require_host_connection, scan_stress_hosts, test_host_connection, uninstall_host_tool

router = APIRouter(prefix="/stress", tags=["stress"])


@router.get("/domestic-gpu/profiles")
def list_domestic_gpu_profiles() -> dict[str, Any]:
    return {"profiles": domestic_gpu_profiles.list_profiles()}


@router.get("/domestic-gpu/packages/jobs")
def list_domestic_gpu_package_jobs() -> dict[str, Any]:
    return {"jobs": domestic_gpu_packages.list_jobs()}


@router.post("/domestic-gpu/packages/download")
def download_domestic_gpu_package(body: dict[str, Any]) -> dict[str, Any]:
    profile = domestic_gpu_profiles.get_profile(str(body.get("profile_id") or ""))
    try:
        return {"ok": True, "job": domestic_gpu_packages.start_download(profile, str(body.get("component") or ""))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/domestic-gpu/packages/pause")
def pause_domestic_gpu_package(body: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"ok": True, "job": domestic_gpu_packages.pause_download(str(body.get("job_id") or ""))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/domestic-gpu/packages/resume")
def resume_domestic_gpu_package(body: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"ok": True, "job": domestic_gpu_packages.resume_download(str(body.get("job_id") or ""))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/domestic-gpu/ascend/catalog")
def domestic_gpu_ascend_catalog() -> dict[str, Any]:
    try:
        return {"ok": True, **ascend_catalog.catalog()}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/domestic-gpu/ascend/refresh")
def refresh_domestic_gpu_ascend_catalog() -> dict[str, Any]:
    try:
        ascend_catalog.refresh_catalog()
        return {"ok": True, **ascend_catalog.catalog()}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/domestic-gpu/ascend/runfile-catalog")
def domestic_gpu_ascend_runfile_catalog() -> dict[str, Any]:
    try:
        return {"ok": True, **ascend_runfile_catalog.load_catalog()}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/domestic-gpu/ascend/runfile-catalog/refresh")
def refresh_domestic_gpu_ascend_runfile_catalog() -> dict[str, Any]:
    try:
        return {"ok": True, **ascend_runfile_catalog.refresh_catalog()}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/domestic-gpu/ascend/runfile-catalog/refresh-async")
def refresh_domestic_gpu_ascend_runfile_catalog_async() -> dict[str, Any]:
    return {"ok": True, "job": catalog_update_jobs.start_job("ascend", ascend_runfile_catalog.refresh_catalog)}


@router.get("/domestic-gpu/ascend/runfile-catalog/update-status")
def domestic_gpu_ascend_runfile_update_status() -> dict[str, Any]:
    return {"ok": True, "job": catalog_update_jobs.latest_job("ascend")}


@router.get("/domestic-gpu/ascend/options")
def domestic_gpu_ascend_options(cann_version_id: str = "", hardware_id: str = "", arch: str = "", os_id: str = "") -> dict[str, Any]:
    try:
        return {"ok": True, **ascend_catalog.options(cann_version_id, hardware_id, arch, os_id)}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/domestic-gpu/ascend/resolve")
def domestic_gpu_ascend_resolve(body: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"ok": True, **ascend_catalog.resolve(body)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/domestic-gpu/ascend/quick-install")
def domestic_gpu_ascend_quick_install(body: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"ok": True, **ascend_catalog.quick_install(body)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/domestic-gpu/profiles")
def create_domestic_gpu_profile(body: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"ok": True, "profile": domestic_gpu_profiles.save_profile(body)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/domestic-gpu/profiles/{profile_id}")
def update_domestic_gpu_profile(profile_id: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"ok": True, "profile": domestic_gpu_profiles.update_profile(profile_id, body)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/domestic-gpu/profiles/{profile_id}")
def delete_domestic_gpu_profile(profile_id: str) -> dict[str, Any]:
    if not domestic_gpu_profiles.delete_profile(profile_id):
        raise HTTPException(status_code=400, detail="该配置为内置配置或不存在")
    return {"ok": True}


@router.get("/operation-logs")
def list_operation_logs(limit: int = 200) -> dict[str, Any]:
    return {"logs": operation_logs.list_logs(limit)}


@router.post("/operation-logs")
def create_operation_log(body: dict[str, Any]) -> dict[str, Any]:
    operation_logs.record(
        "UI", str(body.get("action") or "button"), int(body.get("status") or 200),
        0, str(body.get("message") or ""),
    )
    return {"ok": True}


class StressHostIn(BaseModel):
    name: str = ""
    host: str = ""
    port: int = 22
    username: str = ""
    password: str | None = None
    os: str = "linux"
    system_type: str = "linux"
    distro: str = "generic"
    arch: str = ""
    transport: str = "ssh"
    note: str = ""
    kinds: list[str] = ["x86cpu", "memory", "nvidia_gpu"]
    duration_min: int = 10
    percent: int = 99
    workers: int = 0
    cpu_method: str = "all"
    mem_mb: int = 0
    gpu_index: int = 0
    tool: str = "auto"
    exe_path: str = ""
    parameter_id: str = ""
    gpu_install_enabled: bool = False
    gpu_profile_id: str = "nvidia-570-cuda128"
    result_template_id: str = ""
    disk_options: dict[str, Any] = {}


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
    disk_options: dict[str, Any] = {}
    result_template_id: str = ""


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
    disk_options: dict[str, Any] = {}
    result_template_id: str = ""


class HostStartIn(BaseModel):
    parameter_id: str = ""


class ResultTemplateIn(BaseModel):
    name: str
    kind: str
    kinds: list[str] = []
    format: str = "json"
    title: str = ""
    include_metadata: bool = True
    include_result: bool = False
    include_logs: bool = True
    include_raw: bool = False
    enabled: bool = True
    fields: list[str] = []


class StressSourceIn(BaseModel):
    name: str
    type: str
    location: str
    kinds: list[str] = []
    filename: str = ""


class SourceKindsIn(BaseModel):
    kinds: list[str] = []


class ToolHostIn(BaseModel):
    host_id: str
    source_id: str = ""


class ToolScriptsIn(BaseModel):
    install_script: str | None = None
    uninstall_script: str | None = None
    install_timeout: int | None = None
    uninstall_timeout: int | None = None


class StressScanIn(BaseModel):
    targets: list[dict[str, Any]] = []
    ports: list[int] = [22, 5985]
    timeout: float = 1.0


class GpuProfileIn(BaseModel):
    name: str
    driver_version: str
    cuda_version: str
    minimum_driver: str
    arch: str = "x86_64"
    driver_url: str
    cuda_url: str
    reference: str = ""
    systems: list[str] = []
    gpu_models: list[str] = []


class GpuInstallIn(BaseModel):
    profile_id: str
    driver_id: str = ""
    cuda_id: str = ""
    components: list[str] = ["driver", "cuda"]
    reboot_after: bool = False


class ButtonScriptIn(BaseModel):
    enabled: bool = False
    script: str
    timeout: int | None = None


@router.get("/hosts")
def list_hosts() -> dict[str, Any]:
    hosts = stress_hosts.list_hosts()
    running_install = {
        job.get("host_id")
        for job in install_manager.list() + stress_button_scripts.manager.list()
        if job.get("status") == "running"
    }
    running_gpu = {
        job.get("host_id")
        for job in gpu_profiles.manager.list()
        if job.get("status") == "running"
    }
    for host in hosts:
        if host.get("task_status") == "安装工具中" and host.get("id") not in (running_install | running_gpu):
            stress_hosts.update_task_status(host["id"], "已就绪")
            host["task_status"] = "已就绪"
    return {"hosts": hosts}


@router.get("/hosts/{host_id}/credential")
def get_host_credential(host_id: str) -> dict[str, Any]:
    host = stress_hosts.get_host(host_id)
    if not host:
        raise HTTPException(status_code=404, detail="主机不存在")
    return {"username": host.get("username") or "", "password": host.get("password") or ""}


@router.post("/hosts/scan")
def scan_hosts(body: StressScanIn) -> dict[str, Any]:
    try:
        hosts = asyncio.run(scan_stress_hosts(body.targets, body.ports, body.timeout))
        return {"ok": True, "hosts": hosts, "count": len(hosts)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/hosts")
def create_host(body: StressHostIn) -> dict[str, Any]:
    try:
        payload = body.model_dump()
        existing = stress_hosts.find_host(payload)
        host = stress_hosts.save_host(payload, reuse_endpoint=True)
        operation_logs.record("HOST_SAVE", f"host:{host['id']}", 200, 0, f"{'复用' if existing else '新增'}主机 {host['host']}:{host['port']}")
        return {"ok": True, "host": host, "existing": bool(existing)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/hosts/{host_id}")
def update_host(host_id: str, body: StressHostIn) -> dict[str, Any]:
    existing = stress_hosts.get_host(host_id)
    if not existing:
        raise HTTPException(status_code=404, detail="主机不存在")
    previous = next(item for item in stress_hosts.list_hosts() if item.get("id") == host_id)
    payload = {key: existing.get(key) for key in (
        "name", "host", "port", "username", "os", "system_type", "distro",
        "transport", "note", "kinds", "duration_min", "percent", "workers",
        "cpu_method", "mem_mb", "gpu_index", "tool", "exe_path", "parameter_id",
        "gpu_install_enabled", "gpu_profile_id", "disk_options", "result_template_id",
    )}
    payload.update(body.model_dump(exclude_unset=True))
    try:
        duplicate = stress_hosts.find_host(payload)
        if duplicate and duplicate["id"] != host_id:
            raise ValueError(f"相同地址、端口、用户名和连接类型的主机已存在：{duplicate['name']}（{duplicate['id']}）")
        connection_changed = any(
            payload.get(key) != previous.get(key)
            for key in ("host", "port", "username", "transport")
        ) or bool(body.password)
        stress_hosts.save_host(payload, host_id)
        stress_hosts.update_status(
            host_id, "not_logged_in", "主机参数已更新，请重新连接",
            {} if connection_changed else previous.get("tools") or {},
        )
        updated = next(item for item in stress_hosts.list_hosts() if item.get("id") == host_id)
        return {"ok": True, "host": updated}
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


@router.post("/hosts/{host_id}/install-tools")
def install_tools(host_id: str, tool_id: str = "", source_id: str = "") -> dict[str, Any]:
    try:
        require_host_connection(host_id)
        if tool_id:
            return {"ok": True, "job_id": install_manager.start(host_id, tool_id, source_id)}
        if stress_button_scripts.get_config("install")["enabled"]:
            return {"ok": True, "job_id": stress_button_scripts.manager.start(host_id)}
        return {"ok": True, "job_id": install_manager.start(host_id)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="主机不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/hosts/{host_id}/check-tools")
def check_host_installed_tools(host_id: str, tool_id: str = "", source_id: str = "", component: str = "", vendor: str = "") -> dict[str, Any]:
    try:
        if not tool_id and not component and stress_button_scripts.get_config("check")["enabled"]:
            host = stress_hosts.get_host(host_id)
            result = stress_button_scripts.execute("check", host)
            return {
                "ok": True, "available": result["ok"],
                "checks": [{"name": "按钮功能检测脚本", "ok": result["ok"], "required": True, "detail": result["output"] or ("检测通过" if result["ok"] else "检测失败")}],
                "display_checks": [{"name": "按钮功能检测脚本", "ok": result["ok"], "detail": result["output"]}],
            }
        result = check_host_tools(host_id, tool_id, source_id, component, vendor)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    operation_logs.record(
        "CHECK", f"host:{host_id}", 200 if result["available"] else 409, 0,
        f"主机安装工具检查：{'可用' if result['available'] else '不可用'}",
    )
    result["host"] = next((item for item in stress_hosts.list_hosts() if item.get("id") == host_id), None)
    return result


@router.get("/install-jobs/{job_id}")
def get_install_job(job_id: str) -> dict[str, Any]:
    job = install_manager.get(job_id)
    if not job:
        custom = next((item for item in stress_button_scripts.manager.list() if item.get("id") == job_id), None)
        if not custom:
            raise HTTPException(status_code=404, detail="安装任务不存在")
        return custom
    return job.summary()


@router.get("/install-jobs")
def list_install_jobs(host_id: str = "") -> dict[str, Any]:
    return {"jobs": install_manager.list(host_id) + stress_button_scripts.manager.list(host_id)}


@router.post("/install-jobs/{job_id}/stop")
def stop_install_job(job_id: str) -> dict[str, Any]:
    job = install_manager.get(job_id)
    if not job:
        try:
            cancelled = stress_button_scripts.manager.cancel(job_id)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not cancelled:
            raise HTTPException(status_code=400, detail="当前没有可停止的安装任务")
        return {"ok": True, "job_id": job_id}
    if stress_button_scripts.get_config("stop_install")["enabled"]:
        host = stress_hosts.get_host(job.host_id)
        result = stress_button_scripts.execute("stop_install", host, {"job_id": job_id})
        if not result["ok"]:
            raise HTTPException(status_code=400, detail=f"停止清理脚本失败：{result['output'][-1000:]}")
    if not install_manager.cancel(job_id):
        raise HTTPException(status_code=400, detail="当前没有可停止的安装任务")
    return {"ok": True, "job_id": job_id}


@router.get("/sources")
def list_sources() -> dict[str, Any]:
    return {"sources": stress_sources.list_sources()}


@router.get("/button-scripts")
def list_button_scripts() -> dict[str, Any]:
    return {"configs": stress_button_scripts.list_configs()}


@router.put("/button-scripts/{action}")
def save_button_script(action: str, body: ButtonScriptIn) -> dict[str, Any]:
    try:
        return {"ok": True, "config": stress_button_scripts.save_config(action, body.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/button-scripts/{action}/reset")
def reset_button_script(action: str) -> dict[str, Any]:
    try:
        return {"ok": True, "config": stress_button_scripts.reset_config(action)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/hosts/{host_id}/button-scripts/{action}")
def run_host_button_script(host_id: str, action: str) -> dict[str, Any]:
    if action not in {
        "install_gpu_burn", "uninstall_gpu_burn", "install_nvidia", "uninstall_nvidia",
        "install_ascend", "uninstall_ascend", "check_ascend", "ascend_fetch_packages",
        "ascend_configure_user", "ascend_install_driver",
        "ascend_install_dependencies", "ascend_install_cann", "ascend_verify_cann",
        "ascend_uninstall_cann", "ascend_uninstall_driver", "ascend_verify_uninstall",
    }:
        raise HTTPException(status_code=400, detail="不支持该按钮功能动作")
    try:
        if action.startswith("install_"):
            require_host_connection(host_id)
        return {"ok": True, "job_id": stress_button_scripts.manager.start(host_id, action)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="主机不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/gpu/profiles")
def list_gpu_profiles() -> dict[str, Any]:
    return {"profiles": gpu_profiles.list_profiles()}


@router.post("/gpu/profiles")
def create_gpu_profile(body: GpuProfileIn) -> dict[str, Any]:
    try:
        return {"ok": True, "profile": gpu_profiles.save_profile(body.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/gpu/profiles/{profile_id}")
def edit_gpu_profile(profile_id: str, body: GpuProfileIn) -> dict[str, Any]:
    try:
        return {"ok": True, "profile": gpu_profiles.update_profile(profile_id, body.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/gpu/profiles/{profile_id}")
def delete_gpu_profile(profile_id: str) -> dict[str, Any]:
    try:
        if not gpu_profiles.delete_profile(profile_id):
            raise ValueError("自定义组合不存在或不可删除")
        return {"ok": True}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/gpu/official-versions")
def list_official_gpu_versions(refresh: bool = False, arch: str = "") -> dict[str, Any]:
    try:
        return gpu_profiles.official_versions(refresh, arch)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"获取 NVIDIA 官方版本失败：{exc}") from exc


@router.post("/gpu/official-versions/refresh-async")
def refresh_official_gpu_versions_async() -> dict[str, Any]:
    return {"ok": True, "job": catalog_update_jobs.start_job("nvidia", lambda: gpu_profiles.official_versions(refresh=True))}


@router.get("/gpu/official-versions/update-status")
def official_gpu_versions_update_status() -> dict[str, Any]:
    return {"ok": True, "job": catalog_update_jobs.latest_job("nvidia")}


@router.get("/gpu/official-cache")
def get_official_gpu_cache() -> dict[str, Any]:
    return gpu_profiles.official_cache()


@router.post("/gpu/official-resolve")
def resolve_official_gpu_urls(body: dict[str, str]) -> dict[str, Any]:
    try:
        return gpu_profiles.resolve_official_urls(
            body.get("driver_version") or "", body.get("cuda_version") or "",
            body.get("arch") or "x86_64",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"解析 NVIDIA 官方下载地址失败：{exc}") from exc


@router.post("/gpu/compatibility")
def check_gpu_compatibility(body: dict[str, str]) -> dict[str, Any]:
    return gpu_profiles.check_compatibility(body.get("driver_version") or "", body.get("cuda_version") or "")


@router.get("/gpu/packages")
def list_gpu_packages() -> dict[str, Any]:
    return {"packages": gpu_profiles.list_packages(), "directories": [str(path) for path in gpu_profiles.package_directories()]}


@router.post("/gpu/packages/import")
def import_gpu_package(body: dict[str, str]) -> dict[str, Any]:
    try:
        return {"ok": True, "package": gpu_profiles.import_package(body.get("path") or "")}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/gpu/packages/directory")
def register_gpu_directory(body: dict[str, str]) -> dict[str, Any]:
    try:
        return gpu_profiles.register_package_directory(body.get("path") or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/gpu/packages/upload")
async def upload_gpu_package(file: UploadFile = File(...)) -> dict[str, Any]:
    try:
        return {"ok": True, "package": await gpu_profiles.save_uploaded_package(file.filename or "", file)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/gpu/download")
def download_gpu_package(body: dict[str, str]) -> dict[str, Any]:
    try:
        return {"ok": True, "job_id": gpu_profiles.manager.download(
            body.get("profile_id") or "", body.get("component") or "",
            body.get("system_version") or "generic",
        )}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/gpu/download-combined")
def download_gpu_packages(body: dict[str, str]) -> dict[str, Any]:
    try:
        return {"ok": True, "job_id": gpu_profiles.manager.download_combined(
            body.get("profile_id") or "", body.get("system_version") or "generic",
        )}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/gpu/download-jobs/{job_id}/pause")
def pause_gpu_download(job_id: str) -> dict[str, Any]:
    if not gpu_profiles.manager.pause_download(job_id):
        raise HTTPException(status_code=400, detail="当前没有可暂停的下载任务")
    return {"ok": True, "job_id": job_id}


@router.post("/gpu/jobs/{job_id}/pause")
def pause_gpu_install(job_id: str) -> dict[str, Any]:
    if not gpu_profiles.manager.pause_install(job_id):
        raise HTTPException(status_code=400, detail="安装任务不支持暂停，可等待完成或重试失败步骤")
    return {"ok": True, "job_id": job_id}


@router.post("/gpu/jobs/{job_id}/retry")
def retry_gpu_install(job_id: str) -> dict[str, Any]:
    if not gpu_profiles.manager.retry_install(job_id):
        raise HTTPException(status_code=400, detail="当前没有可重试的 GPU 安装任务")
    return {"ok": True, "job_id": job_id}


@router.post("/gpu/jobs/{job_id}/resume")
def resume_gpu_install(job_id: str) -> dict[str, Any]:
    if not gpu_profiles.manager.resume_install(job_id):
        raise HTTPException(status_code=400, detail="当前没有可继续的 GPU 安装任务")
    return {"ok": True, "job_id": job_id}


@router.post("/gpu/download-jobs/{job_id}/resume")
def resume_gpu_download(job_id: str) -> dict[str, Any]:
    if not gpu_profiles.manager.resume_download(job_id):
        raise HTTPException(status_code=400, detail="当前没有可继续的下载任务")
    return {"ok": True, "job_id": job_id}


@router.post("/gpu/download-jobs/{job_id}/stop")
def stop_gpu_download(job_id: str) -> dict[str, Any]:
    if not gpu_profiles.manager.stop_download(job_id):
        raise HTTPException(status_code=400, detail="当前没有可停止的下载任务")
    return {"ok": True, "job_id": job_id}


@router.post("/hosts/{host_id}/gpu-install")
def install_host_gpu(host_id: str, body: GpuInstallIn) -> dict[str, Any]:
    try:
        require_host_connection(host_id)
        return {"ok": True, "job_id": gpu_profiles.manager.start(
            host_id, body.profile_id, body.driver_id, body.cuda_id,
            body.components, reboot_after=body.reboot_after,
        )}
    except KeyError as exc:
        raise HTTPException(status_code=400, detail="主机不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/hosts/{host_id}/gpu-auto-install")
def auto_install_host_gpu(host_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        require_host_connection(host_id)
        components = (body or {}).get("components") or ["driver", "cuda"]
        profile_id = str((body or {}).get("profile_id") or "")
        return {"ok": True, "job_id": gpu_profiles.manager.start_auto(host_id, components, profile_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/hosts/{host_id}/gpu-uninstall")
def uninstall_host_gpu(host_id: str, components: str = "") -> dict[str, Any]:
    try:
        selected = [item for item in components.split(",") if item] or None
        return {"ok": True, "job_id": gpu_profiles.manager.start_uninstall(host_id, selected)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/hosts/{host_id}/gpu-detect")
def detect_host_gpu(host_id: str) -> dict[str, Any]:
    try:
        return gpu_profiles.detect_host_gpu(host_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/gpu/jobs")
def list_gpu_jobs(host_id: str = "") -> dict[str, Any]:
    return {"jobs": gpu_profiles.manager.list(host_id)}


@router.get("/gpu/jobs/{job_id}")
def get_gpu_job(job_id: str) -> dict[str, Any]:
    job = gpu_profiles.manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="GPU 任务不存在")
    return job


@router.delete("/gpu/jobs/{job_id}")
def delete_gpu_job(job_id: str, delete_files: bool = True) -> dict[str, Any]:
    try:
        if not gpu_profiles.manager.delete_job(job_id, delete_files):
            raise ValueError("GPU 任务不存在")
        return {"ok": True}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/gpu/download-jobs/{job_id}/clean")
def clean_gpu_download(job_id: str) -> dict[str, Any]:
    try:
        if not gpu_profiles.manager.clean_download_files(job_id):
            raise ValueError("下载任务不存在")
        return {"ok": True}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sources")
def create_source(body: StressSourceIn) -> dict[str, Any]:
    try:
        if body.type == "url":
            return {"ok": True, "source": stress_sources.import_url_source(body.name, body.location, body.kinds, body.filename)}
        return {"ok": True, "source": stress_sources.import_source(body.name, body.type, body.location, body.kinds)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sources/validate-url")
def validate_source_url(body: dict[str, str]) -> dict[str, Any]:
    try:
        return {"ok": True, **stress_sources.validate_url(body.get("url") or "")}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sources/{source_id}/pause")
def pause_source_download(source_id: str) -> dict[str, Any]:
    try:
        return {"ok": True, "source": stress_sources.pause_url_download(source_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sources/{source_id}/resume")
def resume_source_download(source_id: str) -> dict[str, Any]:
    try:
        return {"ok": True, "source": stress_sources.resume_url_download(source_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sources/upload")
async def upload_source(
    name: str = Form(...),
    type: str = Form(...),
    kinds: str = Form(""),
    relative_paths: str = Form(""),
    files: list[UploadFile] = File(...),
) -> dict[str, Any]:
    try:
        paths = json.loads(relative_paths or "[]")
        uploaded = [
            {"filename": file.filename or "", "file": file.file, "relative_path": paths[index] if index < len(paths) else file.filename}
            for index, file in enumerate(files)
        ]
        selected_kinds = [item.strip() for item in kinds.split(",") if item.strip()]
        return {"ok": True, "source": stress_sources.import_uploaded_source(name, type, uploaded, selected_kinds)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"测试工具上传失败：{exc}") from exc


@router.put("/sources/{source_id}")
def edit_source_types(source_id: str, body: SourceKindsIn) -> dict[str, Any]:
    try:
        return {"ok": True, "source": stress_sources.update_source_types(source_id, body.kinds)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"源代码导入失败：{exc}") from exc


@router.delete("/sources/{source_id}")
def delete_source(source_id: str) -> dict[str, Any]:
    if not stress_sources.delete_source(source_id):
        raise HTTPException(status_code=404, detail="源代码不存在")
    return {"ok": True}


@router.post("/hosts/{host_id}/disconnect")
def disconnect(host_id: str) -> dict[str, Any]:
    try:
        return disconnect_host(host_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="主机不存在") from exc


@router.post("/hosts/{host_id}/start")
def start_host_task(host_id: str, body: HostStartIn | None = None) -> dict[str, Any]:
    host = stress_hosts.get_host(host_id)
    if not host:
        raise HTTPException(status_code=404, detail="主机不存在")
    if stress_button_scripts.get_config("start")["enabled"]:
        result = stress_button_scripts.execute("start", host)
        if not result["ok"]:
            operation_logs.record("START", f"host:{host_id}", 400, 0, result["output"][-1000:])
            raise HTTPException(status_code=400, detail=f"启动功能脚本失败：{result['output'][-1000:]}")
    availability = check_host_tools(host_id)
    if not availability.get("available"):
        missing = [item["name"] for item in availability.get("checks", []) if item.get("required", True) and not item.get("ok")]
        detail = "压力测试工具未安装或不可用，请先在测试主机工具配置列安装"
        if missing:
            detail += f"：{', '.join(missing)}"
        raise HTTPException(status_code=409, detail=detail)
    payload = {
        "mode": "remote", "host_id": host_id,
        "kinds": host.get("kinds") or ["x86cpu", "memory", "nvidia_gpu"],
        "duration_min": host.get("duration_min") or 10,
        "percent": host.get("percent") or 99,
        "workers": host.get("workers") or 0,
        "cpu_method": host.get("cpu_method") or "all",
        "mem_mb": host.get("mem_mb") or 0,
        "gpu_index": host.get("gpu_index") or 0,
        "tool": host.get("tool") or "auto",
        "exe_path": host.get("exe_path") or "",
        "disk_options": host.get("disk_options") or {},
        "result_template_id": host.get("result_template_id") or "",
    }
    parameter_id = (body or {}).parameter_id or host.get("parameter_id") or ""
    parameter = stress_tools.get_tool(parameter_id) if parameter_id else None
    if parameter is None and parameter_id:
        parameter = next((item for item in stress_tools.TOOL_PRESETS if item.get("id") == parameter_id), None)
    if parameter:
        payload.update({
            "kinds": parameter.get("kinds") or payload["kinds"],
            "duration_min": int(parameter.get("duration_min") or payload["duration_min"]),
            "percent": int(parameter.get("percent") or payload["percent"]),
            "mem_mb": int(parameter.get("mem_mb") or 0),
            "workers": int(parameter.get("workers") or 0),
            "cpu_method": parameter.get("cpu_method") or "all",
            "gpu_index": int(parameter.get("gpu_index") or 0),
            "tool": parameter.get("id") if stress_tools.get_tool(parameter_id) else parameter.get("tool") or payload["tool"],
            "disk_options": parameter.get("disk_options") or {},
            "result_template_id": parameter.get("result_template_id") or "",
        })
        if not payload["result_template_id"]:
            payload["result_template_id"] = (stress_result_templates.default_for_kinds(payload["kinds"]) or {}).get("id") or ""
    try:
        run_id = runtime_manager.start(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "run_id": run_id}


@router.post("/hosts/{host_id}/test-connection")
def test_connection(host_id: str, quiet: bool = False) -> dict[str, Any]:
    try:
        return test_host_connection(host_id, record_log=not quiet)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "run_id": run_id}


@router.post("/hosts/{host_id}/stop")
def stop_host_task(host_id: str) -> dict[str, Any]:
    host = next((item for item in stress_hosts.list_hosts() if item.get("id") == host_id), None)
    if not host:
        raise HTTPException(status_code=404, detail="主机不存在")
    run_id = host.get("active_run_id") or ""
    if not run_id:
        raise HTTPException(status_code=400, detail="当前主机没有运行中的任务")
    if stress_button_scripts.get_config("stop")["enabled"]:
        result = stress_button_scripts.execute("stop", host, {"run_id": run_id})
        if not result["ok"]:
            raise HTTPException(status_code=400, detail=f"停止功能脚本失败：{result['output'][-1000:]}")
    run = runtime_manager.get(run_id)
    if run and run.status in ("pending", "running"):
        runtime_manager.stop(run_id)
    else:
        try:
            cleanup_host_run(host_id, run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    stress_hosts.update_task_status(host_id, "已停止")
    return {"ok": True, "run_id": run_id}


@router.get("/hosts/{host_id}/metrics")
def host_metrics(host_id: str) -> dict[str, Any]:
    try:
        return get_host_metrics(host_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/hosts/{host_id}/export")
def export_host_result(host_id: str, format: str = "") -> Response:
    host = next((item for item in stress_hosts.list_hosts() if item.get("id") == host_id), None)
    if not host:
        raise HTTPException(status_code=404, detail="主机不存在")
    run_id = host.get("last_run_id") or ""
    run = runtime_manager.get(run_id) if run_id else None
    if not run:
        raise HTTPException(status_code=400, detail="该主机还没有可导出的测试结果")
    report = run.result.get("storage_report") if run.result else None
    if run.status not in {"done", "stopped"} and not report:
        raise HTTPException(status_code=409, detail=f"压力测试任务尚未完成，当前状态：{run.status}，完成后才能导出结果")
    detail = run.summary()
    detail["logs"] = run.logs
    detail["metrics"] = run.metrics
    detail["params"] = {**run.params.__dict__, "password": ""}
    if format and format not in {"json", "markdown", "html", "text", "xlsx"}:
        raise HTTPException(status_code=400, detail="不支持的导出格式")
    templates = stress_result_templates.resolve_run_templates(run, detail.get("kinds") or [])
    if templates:
        media_type, extension, content = stress_result_templates.render_run_report(run, host, detail.get("kinds") or [], format)
        safe_name = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", host.get("name") or host_id)
        filename = f"stress-report-{safe_name}-{run.id}.{extension}"
        export_dir = config.DATA_DIR / "stress_results"
        export_dir.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            (export_dir / filename).write_bytes(content)
        else:
            (export_dir / filename).write_text(content, encoding="utf-8")
        operation_logs.record("EXPORT", f"host:{host_id}", 200, 0, f"测试结果已按模板导出：{filename}")
        return Response(content=content, media_type=media_type, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"})
    if report:
        report = {key: value for key, value in report.items() if key != "raw_fio"}
        detail["result"] = {"storage_report": report, "error": run.result.get("error", "")}
    payload = {"host": host, "run": detail, "exported_at": time.time()}
    if report:
        payload["report"] = report
    safe_name = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", host.get("name") or host_id)
    filename = f"storage-report-{safe_name}-{run.id}.json" if report else f"stress-result-{safe_name}-{run.id}.json"
    export_dir = config.DATA_DIR / "stress_results"
    export_dir.mkdir(parents=True, exist_ok=True)
    (export_dir / filename).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    operation_logs.record("EXPORT", f"host:{host_id}", 200, 0, f"测试结果已导出：{filename}")
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/v2/runs/{run_id}/export")
def export_runtime_result(run_id: str, format: str = "") -> Response:
    run = runtime_manager.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    report = run.result.get("storage_report") if run.result else None
    if run.status not in {"done", "stopped"} and not report:
        raise HTTPException(status_code=409, detail=f"压力测试任务尚未完成，当前状态：{run.status}")
    detail = run.summary()
    detail["logs"] = run.logs
    host = stress_hosts.get_host(run.host_id) if run.host_id else None
    detail["params"] = {**run.params.__dict__, "password": ""}
    if format and format not in {"json", "markdown", "html", "text", "xlsx"}:
        raise HTTPException(status_code=400, detail="不支持的导出格式")
    templates = stress_result_templates.resolve_run_templates(run, detail.get("kinds") or [])
    if templates:
        media_type, extension, content = stress_result_templates.render_run_report(run, host, detail.get("kinds") or [], format)
        filename = f"stress-report-{run_id}.{extension}"
        export_dir = config.DATA_DIR / "stress_results"
        export_dir.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            (export_dir / filename).write_bytes(content)
        else:
            (export_dir / filename).write_text(content, encoding="utf-8")
        operation_logs.record("EXPORT", f"run:{run_id}", 200, 0, f"测试结果已按模板导出：{filename}")
        return Response(content=content, media_type=media_type, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"})
    if report:
        report = {key: value for key, value in report.items() if key != "raw_fio"}
        detail["result"] = {"storage_report": report, "error": run.result.get("error", "")}
    payload = {"host": host, "run": detail, "exported_at": time.time()}
    if report:
        payload["report"] = report
    filename = f"storage-report-{run_id}.json" if report else f"stress-result-{run_id}.json"
    export_dir = config.DATA_DIR / "stress_results"
    export_dir.mkdir(parents=True, exist_ok=True)
    (export_dir / filename).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    operation_logs.record("EXPORT", f"run:{run_id}", 200, 0, f"测试结果已导出：{filename}")
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/tools")
def list_tools() -> dict[str, Any]:
    items = [{"value": key, "label": label, "custom": False} for key, label in TOOL_LABELS.items()]
    items.extend({"value": item["id"], "label": item["name"], "custom": True} for item in stress_tools.list_tools())
    return {"tools": items}


@router.get("/result-templates")
def list_result_templates() -> dict[str, Any]:
    return {"templates": stress_result_templates.list_templates()}


@router.post("/result-templates")
def create_result_template(payload: ResultTemplateIn) -> dict[str, Any]:
    try:
        return {"ok": True, "template": stress_result_templates.save_template(payload.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/result-templates/{template_id}")
def update_result_template(template_id: str, payload: ResultTemplateIn) -> dict[str, Any]:
    try:
        return {"ok": True, "template": stress_result_templates.save_template(payload.model_dump(), template_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/result-templates/{template_id}")
def delete_result_template(template_id: str) -> dict[str, Any]:
    if not stress_result_templates.delete_template(template_id):
        raise HTTPException(status_code=404, detail="结果模板不存在")
    return {"ok": True}


@router.get("/tool-configs")
def list_tool_configs() -> dict[str, Any]:
    return {"tools": stress_tools.list_tools()}


@router.get("/tool-presets")
def list_tool_presets() -> dict[str, Any]:
    hidden = stress_tools.hidden_presets()
    return {"presets": [item for item in stress_tools.TOOL_PRESETS if item.get("id") not in hidden]}


@router.delete("/tool-presets/{preset_id}")
def delete_tool_preset(preset_id: str) -> dict[str, Any]:
    if not stress_tools.hide_preset(preset_id):
        raise HTTPException(status_code=404, detail="测试参数不存在")
    return {"ok": True}


async def _tool_request(request: Request) -> tuple[dict[str, Any], Any, Any]:
    if "application/json" in request.headers.get("content-type", ""):
        return await request.json(), None, None
    form = await request.form()
    payload: dict[str, Any] = {}
    for key in (
        "name", "description", "system_types", "dependencies", "hardware_types",
        "command", "build_command", "source_text", "kinds", "duration_min",
        "install_script", "uninstall_script", "install_timeout", "uninstall_timeout",
        "percent", "workers", "cpu_method", "gpu_index", "result_fields",
        "builtin_tool", "source_id", "source_ids", "gpu_profile_id", "kind_commands",
        "host_id", "disk_options", "result_template_id",
    ):
        if key in form:
            payload[key] = form[key]
    for key in ("system_types", "hardware_types", "kinds", "result_fields", "source_ids"):
        value = payload.get(key, "")
        if isinstance(value, str):
            payload[key] = [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(payload.get("kind_commands"), str):
        try:
            payload["kind_commands"] = json.loads(payload["kind_commands"] or "{}")
        except ValueError:
            payload["kind_commands"] = {}
    if isinstance(payload.get("disk_options"), str):
        try:
            payload["disk_options"] = json.loads(payload["disk_options"] or "{}")
        except ValueError:
            payload["disk_options"] = {}
    return payload, form.get("source_file"), form.get("binary_file")


@router.post("/tools")
async def create_tool(request: Request) -> dict[str, Any]:
    payload, source_file, binary_file = await _tool_request(request)
    try:
        return {"ok": True, "tool": stress_tools.save_tool(payload, source_file, binary_file)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/tools/{tool_id}")
async def edit_tool(tool_id: str, request: Request) -> dict[str, Any]:
    if not stress_tools.get_tool(tool_id):
        raise HTTPException(status_code=404, detail="工具不存在")
    payload, source_file, binary_file = await _tool_request(request)
    try:
        return {"ok": True, "tool": stress_tools.save_tool(payload, source_file, binary_file, tool_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/tools/{tool_id}")
def delete_tool(tool_id: str) -> dict[str, Any]:
    if not stress_tools.delete_tool(tool_id):
        raise HTTPException(status_code=404, detail="工具不存在")
    return {"ok": True}


@router.put("/tools/{tool_id}/scripts")
def update_tool_scripts(tool_id: str, body: ToolScriptsIn) -> dict[str, Any]:
    try:
        return {"ok": True, "tool": stress_tools.update_tool_scripts(tool_id, body.model_dump(exclude_unset=True))}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/tools/{tool_id}/install")
def install_tool(tool_id: str, body: ToolHostIn) -> dict[str, Any]:
    try:
        return {"ok": True, "job_id": install_manager.start(body.host_id, tool_id)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/tools/{tool_id}/check")
def check_tool(tool_id: str, body: ToolHostIn) -> dict[str, Any]:
    try:
        result = check_tool_availability(tool_id, body.host_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    operation_logs.record(
        "CHECK", f"tool:{tool_id}", 200 if result["available"] else 409, 0,
        f"工具可用性检查：{'可用' if result['available'] else '不可用'}",
    )
    return result


@router.post("/tools/{tool_id}/uninstall")
def uninstall_tool(tool_id: str, body: ToolHostIn) -> dict[str, Any]:
    try:
        if not body.source_id and stress_button_scripts.get_config("uninstall")["enabled"]:
            host = stress_hosts.get_host(body.host_id)
            tool = stress_tools.get_tool(tool_id)
            result = stress_button_scripts.execute("uninstall", host, {
                "tool_id": tool_id,
                "tool": (tool or {}).get("builtin_tool") or (tool or {}).get("name") or "",
                "paths": tool_installed_path(tool) if tool else "",
            })
            if not result["ok"]:
                raise RuntimeError(f"按钮功能卸载脚本失败：{result['output'][-1000:]}")
            tools = dict(host.get("tools") or {})
            for key in ("custom_tool", "custom_path", "installed_path", "custom_command", "installed_at", "button_script_installed_at"):
                tools.pop(key, None)
            tools["custom_by_kind"] = {
                kind: deployed for kind, deployed in (tools.get("custom_by_kind") or {}).items()
                if (deployed.get("custom_tool") or {}).get("id") != tool_id or (body.source_id and (deployed.get("custom_tool") or {}).get("source_id") != body.source_id)
            }
            stress_hosts.update_status(body.host_id, "connected", "按钮功能卸载脚本执行完成", tools)
            return {"ok": True, "removed_paths": [tool_installed_path(tool)] if tool else [], "output": result["output"]}
        return uninstall_host_tool(tool_id, body.host_id, body.source_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/v2/preview")
def preview_runtime(body: RuntimeRunIn) -> dict[str, Any]:
    payload = body.model_dump()
    params = normalize_request(payload)
    kinds = [kind for kind in payload.get("kinds", []) if kind in ("cpu", "x86cpu", "armcpu", "memory", "disk", "gpu", "nvidia_gpu", "ascend_gpu")]
    if not kinds:
        raise HTTPException(status_code=400, detail="请至少选择一种测试类型")
    tools = {"cuda_driver": payload.get("tool") in ("auto", "cuda-driver"), "gpu_burn": True, "stress_ng": True}
    custom = stress_tools.get_tool(payload.get("tool") or "")
    if custom:
        if custom.get("builtin_tool"):
            tools["effective_tool"] = custom["builtin_tool"]
        else:
            tools.update({
                "custom_tool": custom,
                "custom_path": f"/tmp/xibmc-stress-tools/custom_{custom['id']}",
                "custom_command": custom["command"],
            })
    host = stress_hosts.get_host(payload.get("host_id") or "") if payload.get("host_id") else None
    if host:
        for candidate in resolve_host_tools(host):
            deployed = {
                "custom_tool": candidate,
                "custom_path": f"/tmp/xibmc-stress-tools/custom_{candidate['id']}",
                "custom_command": candidate["command"],
            }
            for kind in candidate.get("kinds") or []:
                tools.setdefault("custom_by_kind", {})[kind] = deployed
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
        "cpu_method", "mem_mb", "gpu_index", "tool", "exe_path", "disk_options", "result_template_id",
    )}
    payload["task_id"] = task_id
    try:
        run_id = runtime_manager.start(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "run_id": run_id}
