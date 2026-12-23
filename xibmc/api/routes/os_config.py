"""操作系统配置采集与导出接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ... import operation_logs, os_config, os_template

router = APIRouter(prefix="/os-config", tags=["servers"])


class ScanIn(BaseModel):
    targets: list[dict[str, Any]] = []
    port: int = 22
    ports: list[int] = []
    timeout: float = 1.0


class CollectIn(BaseModel):
    name: str = ""
    host: str
    port: int = 22
    username: str
    password: str = ""
    use_ipmi: bool = True
    collection_config: dict[str, bool] = {}
    record_id: str = ""


class InstallIpmiIn(BaseModel):
    host: str = ""
    port: int = 22
    username: str = ""
    password: str = ""
    record_id: str = ""


@router.get("/records")
def list_records() -> dict[str, Any]:
    return {"records": os_config.list_records()}


@router.post("/scan")
def scan(payload: ScanIn) -> dict[str, Any]:
    try:
        hosts = os_config.scan_hosts(payload.targets, payload.port, payload.timeout, payload.ports)
        return {"ok": True, "hosts": hosts, "count": len(hosts)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/collect")
def collect(payload: CollectIn) -> dict[str, Any]:
    try:
        return {"ok": True, "record": os_config.collect_record(payload.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/collect/job")
def start_collect(payload: CollectIn) -> dict[str, Any]:
    try:
        return os_config.start_collect_job(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/collect/jobs")
def list_collect_jobs(limit: int = 100) -> dict[str, Any]:
    return {"jobs": os_config.list_collect_jobs(limit)}


@router.get("/collect/jobs/{job_id}")
def get_collect_job(job_id: str) -> dict[str, Any]:
    try:
        return {"ok": True, "job": os_config.get_collect_job(job_id)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/connect")
def connect(payload: CollectIn) -> dict[str, Any]:
    try:
        return {"ok": True, "record": os_config.connect_record(payload.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/install-ipmi")
def install_ipmi(payload: InstallIpmiIn) -> dict[str, Any]:
    try:
        return os_config.install_ipmitool(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/records/{record_id}/ssh/{action}")
def set_ssh_connection(record_id: str, action: str) -> dict[str, Any]:
    try:
        return os_config.set_record_connection(record_id, action)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/ipmi/{action}")
def manage_ipmi(action: str, payload: InstallIpmiIn) -> dict[str, Any]:
    if action not in ("check", "install", "uninstall"):
        raise HTTPException(status_code=404, detail="不支持的 IPMI 操作")
    try:
        return os_config.manage_ipmitool(payload.model_dump(), action)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/ipmi/{action}/job")
def start_ipmi_job(action: str, payload: InstallIpmiIn) -> dict[str, Any]:
    try:
        return os_config.start_ipmi_job(payload.model_dump(), action)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/ipmi/jobs")
def list_ipmi_jobs(limit: int = 100) -> dict[str, Any]:
    return {"ok": True, "jobs": os_config.list_ipmi_jobs(limit)}


@router.get("/ipmi/jobs/{job_id}")
def get_ipmi_job(job_id: str) -> dict[str, Any]:
    try:
        return os_config.get_ipmi_job(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/records/{record_id}")
def get_record(record_id: str) -> dict[str, Any]:
    record = os_config.get_record(record_id)
    if not record:
        raise HTTPException(status_code=404, detail="系统配置记录不存在")
    return {"record": record}


@router.post("/records/{record_id}/gpu/detect")
def detect_gpu(record_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        body = body or {}
        return os_config.detect_gpu(record_id, str(body.get("vendor") or ""), str(body.get("component") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/records/{record_id}/gpu/install")
def install_gpu(record_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        body = body or {}
        return os_config.install_gpu(record_id, str(body.get("profile_id") or ""), body.get("components"), body.get("vendor") or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/records/{record_id}/gpu/profile")
def select_gpu_profile(record_id: str, body: dict[str, str]) -> dict[str, Any]:
    try:
        return os_config.select_gpu_profile(record_id, str(body.get("profile_id") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/records/{record_id}/gpu/uninstall")
def uninstall_gpu(record_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        return os_config.uninstall_gpu(record_id, (body or {}).get("components"), (body or {}).get("vendor") or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/records/{record_id}/credential")
def get_record_credential(record_id: str) -> dict[str, Any]:
    try:
        credential = os_config.get_record_credential(record_id)
        operation_logs.record("CREDENTIAL_VIEW", f"os-config:{record_id}", 200, 0, "查看主机登录凭据")
        return {"ok": True, **credential}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/records/{record_id}")
def update_record(record_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"ok": True, "record": os_config.update_record(record_id, payload)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/records/{record_id}")
def delete_record(record_id: str) -> dict[str, Any]:
    if not os_config.delete_record(record_id):
        raise HTTPException(status_code=404, detail="系统配置记录不存在")
    return {"ok": True}


@router.get("/templates")
def list_templates() -> dict[str, Any]:
    return {"templates": os_config.list_templates()}


@router.get("/template-config")
def get_template_config() -> dict[str, Any]:
    return {"ok": True, "config": os_template.get_config(), "fields": os_template.COLLECTION_FIELDS}


@router.put("/template-config")
def save_template_config(payload: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "config": os_template.save_config(payload)}


@router.get("/log-collection")
def get_log_collection_config() -> dict[str, Any]:
    return {"ok": True, **os_config.get_log_collection_config()}


@router.put("/log-collection")
def save_log_collection_config(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"ok": True, **os_config.save_log_collection_config(payload)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/template-preview")
def preview_template(payload: dict[str, Any]) -> dict[str, Any]:
    config = os_template.normalize_config(payload.get("config"))
    preview = os_template.build_preview(config, str(payload.get("name") or ""), include_disabled=True)
    preview["log_collection"] = os_config.get_log_collection_config()
    return {"ok": True, "preview": preview}


@router.post("/records/{record_id}/template")
def save_template(record_id: str, body: dict[str, str]) -> dict[str, Any]:
    try:
        return {"ok": True, "template": os_config.save_template(record_id, body.get("name") or "")}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/templates/default")
def save_default_template(body: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "template": os_config.save_default_template(body)}


@router.post("/templates/{template_id}/default")
def set_default_template(template_id: str) -> dict[str, Any]:
    try:
        return {"ok": True, "template": os_config.set_default_template(template_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/templates/{template_id}")
def update_template(template_id: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"ok": True, "template": os_config.update_template(template_id, body.get("name") or "", body.get("collection_config"))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/templates/{template_id}")
def delete_template(template_id: str) -> dict[str, Any]:
    try:
        deleted = os_config.delete_template(template_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="系统模板不存在")
    return {"ok": True}


@router.get("/records/{record_id}/export")
def export_record(record_id: str, format: str = "json") -> Response:
    if format == "zip":
        try:
            archive = os_config.export_record_zip(record_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return FileResponse(archive, filename=archive.name, media_type="application/zip")
    try:
        media_type, filename, content = os_config.export_record(record_id, format)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(content=content, media_type=media_type, headers={"Content-Disposition": f"attachment; filename={filename}"})


@router.get("/templates/{template_id}/export")
def export_template(template_id: str, format: str = "json") -> Response:
    try:
        media_type, filename, content = os_config.export_template(template_id, format)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(content=content, media_type=media_type, headers={"Content-Disposition": f"attachment; filename={filename}"})
