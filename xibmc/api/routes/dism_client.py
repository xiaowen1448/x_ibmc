"""DISM 工具配置接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ... import dism_client

router = APIRouter(prefix="/dism-client", tags=["config"])


class DismClientIn(BaseModel):
    enabled: bool | None = None
    source_url: str | None = None
    branch: str | None = None
    binary_path: str | None = None
    architecture: str | None = None
    working_directory: str | None = None
    log_path: str | None = None
    verify_command: str | None = None


@router.get("")
def get_dism_client() -> dict[str, Any]:
    return {"settings": dism_client.get_settings(), "status": dism_client.detect()}


@router.put("")
def save_dism_client(body: DismClientIn) -> dict[str, Any]:
    try:
        return {"ok": True, "settings": dism_client.save_settings(body.model_dump(exclude_unset=True))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/detect")
def detect_dism_client() -> dict[str, Any]:
    return dism_client.detect()


@router.post("/import-source")
def import_dism_source() -> dict[str, Any]:
    try:
        return dism_client.import_source()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
