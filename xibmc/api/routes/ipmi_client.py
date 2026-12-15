"""通用 IPMI 客户端配置接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ... import ipmi_client

router = APIRouter(prefix="/ipmi-client", tags=["config"])


class IpmiClientIn(BaseModel):
    enabled: bool | None = None
    source_url: str | None = None
    branch: str | None = None
    binary_path: str | None = None
    install_path: str | None = None
    dependencies: str | None = None
    configure_command: str | None = None
    build_command: str | None = None
    install_command: str | None = None
    verify_command: str | None = None


@router.get("")
def get_ipmi_client() -> dict[str, Any]:
    return {"settings": ipmi_client.get_settings(), "status": ipmi_client.detect()}


@router.put("")
def save_ipmi_client(body: IpmiClientIn) -> dict[str, Any]:
    try:
        return {"ok": True, "settings": ipmi_client.save_settings(body.model_dump(exclude_unset=True))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/detect")
def detect_ipmi_client() -> dict[str, Any]:
    return ipmi_client.detect()


@router.post("/import-source")
def import_ipmi_source() -> dict[str, Any]:
    try:
        return ipmi_client.import_source()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
