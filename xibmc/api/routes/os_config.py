"""操作系统配置采集与导出接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from ... import os_config

router = APIRouter(prefix="/os-config", tags=["servers"])


class ScanIn(BaseModel):
    targets: list[dict[str, Any]] = []
    port: int = 22
    timeout: float = 1.0


class CollectIn(BaseModel):
    name: str = ""
    host: str
    port: int = 22
    username: str
    password: str = ""
    use_ipmi: bool = True


class InstallIpmiIn(BaseModel):
    host: str
    port: int = 22
    username: str
    password: str = ""


@router.get("/records")
def list_records() -> dict[str, Any]:
    return {"records": os_config.list_records()}


@router.post("/scan")
def scan(payload: ScanIn) -> dict[str, Any]:
    try:
        hosts = os_config.scan_hosts(payload.targets, payload.port, payload.timeout)
        return {"ok": True, "hosts": hosts, "count": len(hosts)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/collect")
def collect(payload: CollectIn) -> dict[str, Any]:
    try:
        return {"ok": True, "record": os_config.collect_record(payload.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/install-ipmi")
def install_ipmi(payload: InstallIpmiIn) -> dict[str, Any]:
    try:
        return os_config.install_ipmitool(payload.model_dump())
    except ValueError as exc:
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


@router.delete("/records/{record_id}")
def delete_record(record_id: str) -> dict[str, Any]:
    if not os_config.delete_record(record_id):
        raise HTTPException(status_code=404, detail="系统配置记录不存在")
    return {"ok": True}


@router.get("/templates")
def list_templates() -> dict[str, Any]:
    return {"templates": os_config.list_templates()}


@router.post("/records/{record_id}/template")
def save_template(record_id: str, body: dict[str, str]) -> dict[str, Any]:
    try:
        return {"ok": True, "template": os_config.save_template(record_id, body.get("name") or "")}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/templates/{template_id}")
def update_template(template_id: str, body: dict[str, str]) -> dict[str, Any]:
    try:
        return {"ok": True, "template": os_config.update_template(template_id, body.get("name") or "")}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/templates/{template_id}")
def delete_template(template_id: str) -> dict[str, Any]:
    if not os_config.delete_template(template_id):
        raise HTTPException(status_code=404, detail="系统模板不存在")
    return {"ok": True}


@router.get("/records/{record_id}/export")
def export_record(record_id: str, format: str = "json") -> Response:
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
